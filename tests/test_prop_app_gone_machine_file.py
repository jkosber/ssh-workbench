"""No state file is written, or rewritten, once the machine file is gone.

Property: for any set of alias machines, any ssh -G answers, a state file from
an earlier run or none, and the machine file deleted or replaced by a folder
before the startup round's last answer, the round leaves the state file as it
was (absent, or byte for byte the earlier one) and creates nothing beside it.
"""

import platform
import shutil
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.aliases import AliasMemory, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, State

pytestmark = [pytest.mark.usefixtures("no_external_actions", "no_app_connections")]

ALIASES = ("alpha-host", "beta-host", "gamma-host")
TARGET = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
EARLIER = AliasMemory(("retired-host",), {}, {})


class Checker:
    """ssh -G answers from `answers` once `hold` is set; 192.0.2.10 is open."""

    def __init__(
        self, answers: dict[str, AliasTarget | None], hold: threading.Event
    ) -> None:
        self.answers = answers
        self.hold = hold
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        self.hold.wait(30)
        return self.answers.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


def tracked_threads(patch: pytest.MonkeyPatch) -> list[threading.Thread]:
    """Record every thread the app starts, so a test can wait for all of them."""
    started: list[threading.Thread] = []

    def thread(*args, **kwargs) -> threading.Thread:
        started.append(threading.Thread(*args, **kwargs))
        return started[-1]

    patch.setattr(app_module, "Thread", thread)
    return started


async def settled(app: SSHWorkbenchApp, pilot, threads: list[threading.Thread]) -> None:
    """Every check has answered and every answer has been handled."""
    await wait_for(pilot, lambda: State.CHECKING not in symbols(app))
    await wait_for(pilot, lambda: not any(thread.is_alive() for thread in threads))
    # Each answer was queued before its thread ended; a callback queued after
    # them runs once they are handled.
    await pilot.pause()
    handled: list[bool] = []
    app.call_later(handled.append, True)
    await wait_for(pilot, lambda: handled)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    answers=st.lists(st.sampled_from([TARGET, None]), min_size=1, max_size=3),
    removal=st.sampled_from(["delete", "folder"]),
    earlier=st.booleans(),
)
async def test_a_round_writes_no_state_once_the_machine_file_is_gone(
    answers: list[AliasTarget | None], removal: str, earlier: bool
) -> None:
    hold = threading.Event()
    machines = tuple(
        Machine(f"machine-{index}", f"Machine {index}", alias=ALIASES[index])
        for index in range(len(answers))
    )
    computer = platform.node()
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text(
            "".join(f"Host {machine.alias}\n" for machine in machines),
            encoding="utf-8",
        )
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        state = state_path(path, computer)
        before = format_state(EARLIER, computer) if earlier else None
        if before is not None:
            state.write_text(before, encoding="utf-8")
        threads = tracked_threads(patch)
        checker = Checker(
            {machine.alias: answer for machine, answer in zip(machines, answers)},
            hold,
        )
        app = SSHWorkbenchApp(
            machines, config_path=path, file_text=text, checker=checker
        )
        try:
            async with app.run_test(size=(60, 16)) as pilot:
                await wait_for(pilot, lambda: len(checker.resolved) == len(machines))
                path.unlink()
                if removal == "folder":
                    path.mkdir()
                hold.set()
                await settled(app, pilot, threads)
                if before is None:
                    assert not state.exists()
                else:
                    assert state.read_text(encoding="utf-8") == before
                assert sorted(item.name for item in root.iterdir()) == sorted(
                    ["ssh", path.name, *([state.name] if earlier else [])]
                    if removal == "folder"
                    else ["ssh", *([state.name] if earlier else [])]
                )
        finally:
            hold.set()
            if path.is_dir():
                shutil.rmtree(path)
