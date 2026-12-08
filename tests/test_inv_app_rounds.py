"""Implicit invariants of the app's status rounds, ssh -G runs and alias review.

The app starts every check, review and ssh -G run in a daemon thread. Here each
thread is held when the app starts it and runs on the event loop only when a
drawn schedule says so, so Hypothesis chooses the interleaving: which thread
finishes first, when R, a timer round or a save comes, when a thread cannot
start, and when the app quits. Textual delivers each result as it would from a
real thread. The checker is fake and every name, address and file is fictional,
in a temporary folder per example.

scripts/proofs/app_rounds.py runs the same harness on every schedule up to a
length bound.
"""

import asyncio
import os
import platform
import socket
import tempfile
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

import pytest
from external_boundaries import EXTERNAL_BOUNDARIES
from hypothesis import event, given, settings
from hypothesis import strategies as st
from textual.message import Message

from ssh_workbench import app as app_module
from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    parse_state,
    state_path,
)
from ssh_workbench.app import (
    AliasesReviewed,
    KeyTargetResolved,
    SSHWorkbenchApp,
    StatusFinished,
)
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions"),
]

ALIASES = ("alpha-host", "beta-host", "gamma-host")
# A Host name no machine uses: it can replace a vanished alias.
NAMES = (*ALIASES, "delta-host")
TARGETS = (
    None,
    AliasTarget("192.0.2.10", 22, proxied=False, user="dev"),
    AliasTarget("192.0.2.11", 22, proxied=True, user="dev"),
    AliasTarget("192.0.2.12", 2222, proxied=False, user="ops"),
)
OPEN_HOSTS = frozenset({"192.0.2.10", "192.0.2.50"})
COMPUTER = platform.node()

# Invariant names, as the violations report them.
SSH_G_ONLY_STARTUP_AND_R = "ssh-g-only-at-startup-and-r"
NO_OVERLAPPING_RESOLVES = "no-overlapping-resolves"
RESOLVE_COUNT_MATCHES = "resolve-count-matches"
STALE_RESULTS_DROPPED = "stale-results-dropped"
TIMER_WAITS = "timer-waits-for-the-round"
STATE_WRITES = "state-writes-only-when-settled"
NOTHING_AFTER_STOP = "nothing-after-stop"
NO_STUCK_CHECKING = "no-stuck-checking"
MISSING_NOT_CHECKED = "missing-alias-never-checked"
INVARIANTS = (
    SSH_G_ONLY_STARTUP_AND_R,
    NO_OVERLAPPING_RESOLVES,
    RESOLVE_COUNT_MATCHES,
    STALE_RESULTS_DROPPED,
    TIMER_WAITS,
    STATE_WRITES,
    NOTHING_AFTER_STOP,
    NO_STUCK_CHECKING,
    MISSING_NOT_CHECKED,
)

# The kinds of thread that run ssh -G for a startup or R round.
RESOLVING = frozenset({"review", "resolving"})
# Where a resolving thread may start: startup, R, or the review's answer.
RESOLVE_CONTEXTS = frozenset({"mount", "refresh", "run:review"})
RESULTS = (StatusFinished, AliasesReviewed, KeyTargetResolved)


@dataclass
class Scenario:
    machines: tuple[Machine, ...]
    # Literal Host names in the fictional SSH config.
    hosts: tuple[str, ...]
    # The state an earlier run saved, if any.
    state: AliasMemory | None
    # What the fake ssh -G says for each name.
    targets: dict[str, AliasTarget | None]
    steps: tuple[tuple, ...]


class Held:
    """A thread the app started; it runs when the schedule says so."""

    def __init__(self, harness: Harness, target: Callable, args: tuple) -> None:
        self.harness = harness
        self.target = target
        self.args = args
        self.kind = ""
        self.context = ""
        self.generation = 0

    def start(self) -> None:
        self.harness.started(self)


class Checker:
    def __init__(self, harness: Harness, targets: dict) -> None:
        self.harness = harness
        self.targets = targets

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.harness.calls.append(("ssh -G", alias))
        running = self.harness.running
        if running is None or running.kind not in RESOLVING:
            kind = running.kind if running else "the event loop"
            self.harness.fail(SSH_G_ONLY_STARTUP_AND_R, f"ssh -G {alias} from {kind}")
        return self.targets.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        self.harness.calls.append(("port", f"{host}:{port}"))
        return host in OPEN_HOSTS


@dataclass
class Harness:
    scenario: Scenario
    root: Path
    app: SSHWorkbenchApp | None = None
    pending: list[Held] = field(default_factory=list)
    # Resolving threads whose result the app has not handled yet.
    outstanding: set[Held] = field(default_factory=set)
    running: Held | None = None
    context: str = "mount"
    generation: int = 0
    created: int = 0
    fail_next: bool = False
    stopped: bool = False
    # Threads still held once the schedule's steps are done.
    pending_after_steps: int = 0
    calls: list[tuple[str, str]] = field(default_factory=list)
    posted: list[Message] = field(default_factory=list)
    dispatched: list[Message] = field(default_factory=list)
    owners: dict[int, Held] = field(default_factory=dict)
    writes: list[tuple[Path, str]] = field(default_factory=list)
    violations: list[tuple[str, str]] = field(default_factory=list)
    # How often each interesting interleaving came up, for Hypothesis's statistics.
    seen: Counter[str] = field(default_factory=Counter)
    # Each StatusFinished handled since the last step: the message, its round,
    # the app's round and the online addresses before it was handled.
    stale_watch: list[tuple[StatusFinished, int, int, dict]] = field(
        default_factory=list
    )

    def fail(self, invariant: str, detail: str) -> None:
        self.violations.append((invariant, detail))

    # The thread boundary: app_module.Thread builds one of these.
    def thread(self, target: Callable, args: tuple = (), daemon=None) -> Held:
        return Held(self, target, args)

    def started(self, held: Held) -> None:
        if self.fail_next:
            self.fail_next = False
            self.seen["a thread could not start"] += 1
            raise RuntimeError("fictional: can't start new thread")
        name = held.target.__name__
        if name == "_review_aliases":
            held.kind = "review"
        elif name == "_check":
            machine, resolve = held.args[1], held.args[2]
            resolving = resolve and machine.alias is not None
            held.kind = "resolving" if resolving else "port"
            # The review found this alias gone: no ssh -G, no port check.
            missing = self.app._missing if self.app is not None else {}
            if machine.alias is not None and machine.alias in missing:
                self.fail(MISSING_NOT_CHECKED, f"{held.kind} check of a missing alias")
        else:
            held.kind = name
        held.context = self.context
        self.created += 1
        if held.kind in RESOLVING:
            if held.context not in RESOLVE_CONTEXTS:
                self.fail(
                    SSH_G_ONLY_STARTUP_AND_R,
                    f"{held.kind} thread started by {held.context}",
                )
            if held.kind == "review":
                if self.outstanding:
                    self.fail(
                        NO_OVERLAPPING_RESOLVES,
                        f"review started beside {len(self.outstanding)} resolving",
                    )
                self.generation += 1
            held.generation = self.generation
            self.outstanding.add(held)
        self.pending.append(held)

    def post(self, original: Callable[[Message], bool]) -> Callable:
        def post_message(message: Message) -> bool:
            if isinstance(message, RESULTS):
                if self.stopped:
                    self.fail(NOTHING_AFTER_STOP, f"posted {type(message).__name__}")
                self.posted.append(message)
                if self.running is not None:
                    self.owners[id(message)] = self.running
            return original(message)

        return post_message

    def hook(self, message: Message) -> None:
        if not isinstance(message, (StatusFinished, AliasesReviewed)):
            return
        self.dispatched.append(message)
        owner = self.owners.pop(id(message), None)
        if owner is not None:
            self.outstanding.discard(owner)
        app = self.app
        if isinstance(message, StatusFinished) and app is not None:
            self.stale_watch.append(
                (message, message.round, app._round, dict(app._online))
            )

    def record_write(self, real: Callable[[Path, str], None]) -> Callable:
        def save_state(path: Path, text: str) -> None:
            app = self.app
            if self.stopped or app is None:
                self.fail(
                    NOTHING_AFTER_STOP, "state file written after the app stopped"
                )
            else:
                expected = state_path(app.config_path, COMPUTER)
                if path != expected:
                    self.fail(STATE_WRITES, f"wrote {path.name}, not {expected.name}")
                if not app.config_path.is_file():
                    self.fail(STATE_WRITES, "wrote state without a machine file")
                memory = app._memory
                if memory is None or parse_state(text, COMPUTER) != memory:
                    self.fail(STATE_WRITES, "written text does not parse back")
                if memory is not None and text != format_state(memory, COMPUTER):
                    self.fail(STATE_WRITES, "written text is not the memory's")
                if self.writes and self.writes[-1][1] == text:
                    self.fail(STATE_WRITES, "the same text written twice in a row")
                settled = not app._resolving and not app._pending_aliases
                if self.context == "save":
                    self.seen["a form save wrote the state"] += 1
                if not settled and self.context != "save":
                    self.fail(
                        STATE_WRITES, f"written mid-round from {self.context or '?'}"
                    )
            self.writes.append((path, text))
            real(path, text)

        return save_state

    def run_thread(self, held: Held) -> int:
        self.pending.remove(held)
        before = len(self.posted)
        self.running = held
        try:
            held.target(*held.args)
        finally:
            self.running = None
        if len(self.posted) == before:
            self.outstanding.discard(held)
        return len(self.posted) - before

    async def drain(self, pilot) -> None:
        await settle(lambda: len(self.dispatched) == len(self.posted))

    def check_settled_step(self) -> None:
        """What holds whenever every posted result has been handled."""
        app = self.app
        if app._resolves_running != len(self.outstanding) or app._resolves_running < 0:
            self.fail(
                RESOLVE_COUNT_MATCHES,
                f"count {app._resolves_running}, outstanding {len(self.outstanding)}",
            )
        offered = app.check_action("refresh", ()) is True
        if offered != (not self.outstanding):
            self.fail(RESOLVE_COUNT_MATCHES, f"R offered={offered} beside resolves")
        if len({held.generation for held in self.outstanding}) > 1:
            self.fail(NO_OVERLAPPING_RESOLVES, "resolves of two rounds outstanding")
        listed = {machine.id for machine in app.machines}
        for message, sent, round_then, online_before in self.stale_watch:
            if sent > round_then:
                self.fail(STALE_RESULTS_DROPPED, "a result from a future round")
            stale = sent != round_then
            if stale:
                self.seen["a stale result arrived"] += 1
            if (stale or message.machine_id not in listed) and (
                app._statuses.get(message.machine_id) is message.status
            ):
                self.fail(STALE_RESULTS_DROPPED, f"round {sent} status shown")
            if stale and app._online != online_before:
                self.fail(STALE_RESULTS_DROPPED, "a stale result changed an address")
        self.stale_watch.clear()

    async def step(self, pilot, step: tuple) -> bool:
        """Run one step; False once the app has quit."""
        app = self.app
        kind = step[0]
        if kind == "run":
            if self.pending:
                held = self.pending[step[1] % len(self.pending)]
                self.context = f"run:{held.kind}"
                self.run_thread(held)
                await self.drain(pilot)
        elif kind == "refresh":
            self.context = "refresh"
            app.action_refresh()
        elif kind == "timer":
            busy = app._resolving or bool(app._checking)
            before = (app._round, self.created)
            self.context = "timer"
            app._timer_round()
            if busy:
                self.seen["a timer round met a busy round"] += 1
            if busy and (app._round, self.created) != before:
                self.fail(TIMER_WAITS, "a timer round ran beside a busy round")
        elif kind == "save":
            if app._resolving:
                self.seen["a save during a resolving round"] += 1
            self.context = "save"
            problem = self.save(step[1], step[2], step[3])
            if problem is not None:
                self.fail(STATE_WRITES, f"fictional save failed: {problem}")
            await settle(lambda: not app._rebuilding)
            # A person needs a key press or two before the next action; by
            # then the rebuilt list's own messages have reached the app.
            await pilot.pause()
        elif kind == "fail":
            self.fail_next = True
        elif kind == "quit":
            return False
        self.context = ""
        self.check_settled_step()
        return True

    def save(self, variant: int, position: int, alias: str | None) -> str | None:
        """A form save (A or E) or a delete, as the app performs them."""
        app = self.app
        machines = list(app.machines)
        position %= len(machines)
        if variant == 3 and len(machines) > 1:
            del machines[position]
            return app._save(machines, min(position, len(machines) - 1))
        if variant == 2:
            index = len(machines) + self.created
            machines.append(machine(f"added-{index}", alias, index))
            position = len(machines) - 1
        elif variant == 1:
            old = machines[position]
            machines[position] = machine(old.id, alias, position)
        return app._save_one(machines, position)

    async def finish(self, pilot) -> None:
        """Let every held thread finish, oldest first; then nothing is checking."""
        while self.pending:
            self.context = f"run:{self.pending[0].kind}"
            self.run_thread(self.pending[0])
            await self.drain(pilot)
            self.context = ""
            self.check_settled_step()
        app = self.app
        checking = [
            machine.id
            for machine in app.machines
            if app._status_of(machine).state is State.CHECKING
        ]
        if checking or app._resolving or app._checking or app._resolves_running:
            self.fail(
                NO_STUCK_CHECKING,
                f"checking={checking} resolving={app._resolving} "
                f"running={app._resolves_running}",
            )
        if app.check_action("refresh", ()) is not True:
            self.fail(NO_STUCK_CHECKING, "R not offered once everything reported")


async def settle(predicate: Callable[[], bool]) -> None:
    """Yield to the app until the predicate holds. No pilot.pause: waiting
    for an idle CPU costs more than the handlers it waits for."""
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.001)


def machine(machine_id: str, alias: str | None, index: int) -> Machine:
    if alias is not None:
        return Machine(machine_id, f"Machine {machine_id}", alias=alias)
    return Machine(
        machine_id, f"Machine {machine_id}", addresses=(f"192.0.2.{50 + index % 50}",)
    )


async def run_schedule(scenario: Scenario) -> Harness:
    """Run the app through the scenario's steps; the harness lists violations."""
    with tempfile.TemporaryDirectory(prefix="inv-app-rounds-") as folder:
        root = Path(folder)
        harness = Harness(scenario, root)
        await _run(harness)
        return harness


async def _run(harness: Harness) -> None:
    scenario, root = harness.scenario, harness.root
    ssh = root / "ssh"
    ssh.mkdir()
    (ssh / "config").write_text(
        "".join(f"Host {name}\n    HostName 192.0.2.10\n" for name in scenario.hosts),
        encoding="utf-8",
    )
    config = root / "machines.toml"
    text = format_machines(scenario.machines)
    config.write_text(text, encoding="utf-8")
    state = state_path(config, COMPUTER)
    if scenario.state is not None:
        state.write_text(format_state(scenario.state, COMPUTER), encoding="utf-8")

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("an external action in an invariant run")

    with ExitStack() as stack:
        stack.enter_context(
            mock.patch.dict(
                os.environ,
                {
                    "APPDATA": str(root / "user"),
                    "XDG_CONFIG_HOME": str(root / "user"),
                    "SSH_WORKBENCH_SSH_DIR": str(ssh),
                },
            )
        )
        for name in EXTERNAL_BOUNDARIES:
            stack.enter_context(mock.patch(name, refuse))
        stack.enter_context(mock.patch.object(socket.socket, "connect", refuse))
        stack.enter_context(mock.patch.object(socket.socket, "connect_ex", refuse))
        stack.enter_context(mock.patch.object(app_module, "Thread", harness.thread))
        stack.enter_context(
            mock.patch.object(
                app_module, "save_state", harness.record_write(app_module.save_state)
            )
        )
        app = SSHWorkbenchApp(
            scenario.machines,
            config_path=config,
            file_text=text,
            checker=Checker(harness, scenario.targets),
        )
        harness.app = app
        app.post_message = harness.post(app.post_message)
        quit_early = False
        async with app.run_test(message_hook=harness.hook) as pilot:
            await settle(lambda: app._round >= 1)
            harness.context = ""
            harness.check_settled_step()
            for step in scenario.steps:
                if not await harness.step(pilot, step):
                    quit_early = True
                    break
            harness.pending_after_steps = len(harness.pending)
            if not quit_early:
                await harness.finish(pilot)
                return
            app.exit()
        # The app has stopped. Every thread still held now gets to run.
        harness.stopped = True
        if harness.pending:
            harness.seen["threads still held at quit"] += 1
        calls = len(harness.calls)
        before = state.read_bytes() if state.exists() else None
        while harness.pending:
            harness.run_thread(harness.pending[0])
        if len(harness.calls) != calls:
            harness.fail(NOTHING_AFTER_STOP, f"{len(harness.calls) - calls} calls")
        after = state.read_bytes() if state.exists() else None
        if after != before:
            harness.fail(NOTHING_AFTER_STOP, "the state file changed after stop")


@st.composite
def scenarios(draw: st.DrawFn, quit: bool) -> Scenario:
    aliases = st.sampled_from((*ALIASES, None))
    count = draw(st.integers(1, 3))
    machines = tuple(
        machine(f"m{index}", draw(aliases), index) for index in range(count)
    )
    hosts = tuple(draw(st.lists(st.sampled_from(NAMES), unique=True, max_size=4)))
    targets = {name: draw(st.sampled_from(TARGETS)) for name in NAMES}
    state = None
    if draw(st.booleans()):
        listed = draw(st.lists(st.sampled_from(NAMES), unique=True, max_size=4))
        records = {}
        for alias in listed:
            target = draw(st.sampled_from(TARGETS[1:]))
            if alias in ALIASES and draw(st.booleans()):
                records[alias] = AliasRecord(target.host, target.user, target.port)
        state = AliasMemory(tuple(listed), records, {})
    step = st.one_of(
        st.tuples(st.just("run"), st.integers(0, 7)),
        st.just(("refresh",)),
        st.just(("timer",)),
        st.tuples(st.just("save"), st.integers(0, 3), st.integers(0, 3), aliases),
        st.just(("fail",)),
    )
    steps = draw(st.lists(step, max_size=14))
    if quit:
        steps.insert(draw(st.integers(0, len(steps))), ("quit",))
    return Scenario(machines, hosts, state, targets, tuple(steps))


def report(harness: Harness) -> list[str]:
    for name in harness.seen:
        event(name)
    return [f"{name}: {detail}" for name, detail in harness.violations]


# The headless app costs about half a second per example and a save as much
# again: the gate draws a few, --hypothesis-profile=explore its full count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(scenarios(quit=False))
async def test_rounds_keep_their_invariants(scenario: Scenario) -> None:
    harness = await run_schedule(scenario)
    assert report(harness) == []


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(scenarios(quit=True))
async def test_nothing_happens_after_the_app_stops(scenario: Scenario) -> None:
    harness = await run_schedule(scenario)
    assert report(harness) == []


async def test_the_harness_sees_a_full_round() -> None:
    """The scheduler really runs the app's threads: a startup round with a
    vanished alias reviews, resolves, checks and writes the state file."""
    scenario = Scenario(
        machines=(
            machine("m0", "alpha-host", 0),
            machine("m1", "beta-host", 1),
            machine("m2", None, 2),
        ),
        hosts=("beta-host", "delta-host"),
        state=AliasMemory(
            ("alpha-host", "beta-host"),
            {"alpha-host": AliasRecord("192.0.2.10", "dev", 22)},
            {},
        ),
        targets={"beta-host": TARGETS[1], "delta-host": TARGETS[1]},
        steps=(),
    )
    harness = await run_schedule(scenario)
    assert report(harness) == []
    assert sorted(harness.calls) == [
        ("port", "192.0.2.10:22"),
        ("port", "192.0.2.52:22"),
        ("ssh -G", "beta-host"),
        ("ssh -G", "delta-host"),
    ]
    expected = state_path(Path("machines.toml"), COMPUTER).name
    assert [path.name for path, _ in harness.writes] == [expected]
    assert harness.generation == 1
