"""Property: a save while the startup or R review, or its ssh -G, still runs
keeps what they answer.

Check threads are queued, not started, and the test runs them one at a time in
a drawn order between drawn saves and R presses. Once all have run, each
machine shows what the review and ssh -G said, as with no save, except that an
alias kept by a save while an R review ran is no longer missing.
"""

import platform
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    load_state,
    state_path,
)
from ssh_workbench.app import (
    AliasesReviewed,
    SSHWorkbenchApp,
    StatusFinished,
    StatusSymbol,
)
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, MachineStatus, State, check_machine

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_external_actions")]

ALIASES = ("alpha-host", "beta-host", "gamma-host")
OPEN = "192.0.2.10"
CLOSED = "192.0.2.20"
# What ssh -G answers for an alias: nothing, an open or closed port, a proxy.
ANSWERS = (
    None,
    AliasTarget(OPEN, 22, proxied=False, user="dev"),
    AliasTarget(CLOSED, 22, proxied=False, user="dev"),
    AliasTarget(OPEN, 22, proxied=True, user="dev"),
)


WAITS = MachineStatus(State.UNKNOWN, reason="press R to resolve this alias")


def port_open(host: str, port: int) -> bool:
    return host == OPEN


class Checker:
    def __init__(self, targets: dict[str, AliasTarget | None]) -> None:
        self.targets = targets

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        return self.targets.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        return port_open(host, port)


class DirectApp(SSHWorkbenchApp):
    """Hands each check and review report to the test instead of the message
    queue; the test passes it to the app's handler, so it lands at a known
    moment between saves and R presses."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.reports: list[StatusFinished | AliasesReviewed] = []

    def post_message(self, message) -> bool:
        if isinstance(message, StatusFinished | AliasesReviewed):
            self.reports.append(message)
            return True
        return super().post_message(message)

    def deliver(self) -> None:
        (message,) = self.reports
        self.reports.clear()
        if isinstance(message, StatusFinished):
            self.on_status_finished(message)
        else:
            self.on_aliases_reviewed(message)


@st.composite
def setups(draw):
    aliases = draw(st.lists(st.sampled_from(ALIASES), unique=True, max_size=3))
    direct = draw(st.integers(0 if aliases else 1, 2))
    kinds = draw(st.permutations([*aliases, *([None] * direct)]))
    machines = tuple(
        Machine(f"m{index}", f"Machine {index}", alias=alias)
        if alias
        else Machine(
            f"m{index}", f"Machine {index}", addresses=(OPEN, CLOSED)[index % 2 :]
        )
        for index, alias in enumerate(kinds)
    )
    listed = draw(st.sets(st.sampled_from(aliases))) if aliases else set()
    unlisted = [alias for alias in aliases if alias not in listed]
    # Unlisted aliases with a record from the last run are missing.
    recorded = draw(st.sets(st.sampled_from(unlisted))) if unlisted else set()
    targets = {alias: draw(st.sampled_from(ANSWERS)) for alias in aliases}
    return machines, sorted(listed), recorded, targets


def missing_at_start(setup) -> set[str]:
    machines, listed, recorded, _ = setup
    return {m.alias for m in machines if m.alias in recorded}


def checked_aliases(setup) -> set[str]:
    machines, _, _, _ = setup
    return {m.alias for m in machines if m.alias} - missing_at_start(setup)


def is_review(job: tuple) -> bool:
    return job[0].__name__ == "_review_aliases"


def is_ssh_g(job: tuple) -> bool:
    # _check(round, machine, resolve, ...) for an alias runs ssh -G.
    target, arguments = job
    return target.__name__ == "_check" and arguments[2] and bool(arguments[1].alias)


async def drive(setup, data, phase: str) -> None:
    """Start the app, reach `phase` and save there, wander, then let every
    queued check run; each machine must then show the answers."""
    machines, listed, recorded, targets = setup
    jobs: list[tuple] = []

    class QueuedThread:
        def __init__(self, target, args=(), daemon=None) -> None:
            self.job = (target, args)

        def start(self) -> None:
            jobs.append(self.job)

    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text(
            "".join(f"Host {name}\n    HostName {OPEN}\n" for name in listed),
            encoding="utf-8",
        )
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        computer = platform.node()
        state = state_path(path, computer)
        records = {alias: AliasRecord(OPEN, "dev", 22) for alias in recorded}
        state.write_text(
            format_state(AliasMemory(tuple(listed), dict(records), {}), computer),
            encoding="utf-8",
        )
        patch.setattr(app_module, "Thread", QueuedThread)
        # No timer round: only saves and R start rounds here.
        patch.setattr(app_module, "STATUS_INTERVAL", 3600.0)
        app = DirectApp(
            machines, config_path=path, file_text=text, checker=Checker(targets)
        )
        # The model: aliases missing now, those with a record from a run when
        # they were listed, and those kept by a save while no review ran: they
        # wait for R, as an alias ssh -G has never answered for.
        missing: set[str] = set()
        remembered = set(recorded)
        waiting: set[str] = set()

        def reviewing() -> bool:
            return any(is_review(job) for job in jobs)

        def run(index: int) -> None:
            nonlocal missing
            job = jobs.pop(index)
            if is_review(job):
                # The review's round runs ssh -G for every alias not missing.
                waiting.clear()
                missing = {
                    m.alias
                    for m in machines
                    if m.alias and m.alias not in listed and m.alias in remembered
                }
            job[0](*job[1])
            app.deliver()

        def run_drawn(keep=lambda job: False) -> None:
            """Run queued jobs in a drawn order, a drawn number of them, never
            one that `keep` holds back."""
            for _ in range(data.draw(st.integers(0, len(jobs)), label="run")):
                free = [i for i, job in enumerate(jobs) if not keep(job)]
                if not free:
                    return
                run(data.draw(st.sampled_from(free), label="job"))

        def save(index: int) -> None:
            alias = machines[index].alias
            if alias in missing:
                # Saving keeps the alias; a review running now forgets it too,
                # and without one the alias waits for R.
                missing.discard(alias)
                remembered.discard(alias)
                if not reviewing():
                    waiting.add(alias)
            # What a save from the form does to the checks, without rewriting
            # the file and rebuilding the panes (slow): it keeps a missing
            # alias, then starts a round that does not resolve.
            if alias in app._missing:
                app._forget_alias(alias)
            app._start_round(resolve=False)

        async def press_r() -> None:
            rounds = app._round
            # What R does; pressing it waits for a screen refresh, which is slow.
            assert app.check_action("refresh", ()) is True
            app.action_refresh()
            await wait_for(pilot, lambda: app._round == rounds + 1)

        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: app._round == 1)
            everyone = range(len(machines))
            if phase == "review":
                run_drawn(keep=is_review)
                save(data.draw(st.sampled_from(everyone), label="save"))
            elif phase == "ssh-g":
                run_drawn(keep=lambda job: is_review(job) or is_ssh_g(job))
                run(next(i for i, job in enumerate(jobs) if is_review(job)))
                run_drawn(keep=is_ssh_g)
                save(data.draw(st.sampled_from(everyone), label="save"))
            else:
                while jobs:
                    run(data.draw(st.integers(0, len(jobs) - 1), label="job"))
                await press_r()
                run_drawn(keep=is_review)
                kept = [i for i, m in enumerate(machines) if m.alias in missing]
                save(data.draw(st.sampled_from(kept), label="keep"))
            for _ in range(data.draw(st.integers(0, 3), label="steps")):
                choices = ["save"]
                if jobs:
                    choices.append("job")
                if app.check_action("refresh", ()) is True:
                    choices.append("r")
                step = data.draw(st.sampled_from(choices), label="step")
                if step == "job":
                    run(data.draw(st.integers(0, len(jobs) - 1), label="job"))
                elif step == "r":
                    await press_r()
                else:
                    save(data.draw(st.sampled_from(everyone), label="save"))
            while jobs:
                run(data.draw(st.integers(0, len(jobs) - 1), label="job"))
            # Every review and ssh -G has reported: R is offered again.
            assert app.check_action("refresh", ()) is True
            expected = []
            for machine in machines:
                if machine.alias in missing:
                    expected.append(State.NOT_FOUND)
                    continue
                target = targets.get(machine.alias) if machine.alias else None
                status = check_machine(machine, target, port_open)
                if machine.alias in waiting:
                    status = WAITS
                assert app._status_of(machine) == status, machine
                expected.append(status.state)
            assert [w.state for w in app.query(StatusSymbol)] == expected
            # The round's answers reached the state file.
            saved = load_state(state, computer)
            for alias in listed:
                if targets[alias] is not None:
                    assert alias in saved.records, (alias, saved)
            for alias in missing:
                assert alias in saved.records, (alias, saved)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(setups().filter(lambda setup: any(m.alias for m in setup[0])), st.data())
async def test_a_save_during_the_review_keeps_it(setup, data) -> None:
    await drive(setup, data, "review")


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(setups().filter(checked_aliases), st.data())
async def test_a_save_during_ssh_g_keeps_its_answer(setup, data) -> None:
    await drive(setup, data, "ssh-g")


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(setups().filter(missing_at_start), st.data())
async def test_a_missing_alias_kept_during_r_stays_kept(setup, data) -> None:
    await drive(setup, data, "kept")
