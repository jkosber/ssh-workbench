"""Property: status timer ticks during the startup review never replace it.

Fix 044cd86 (timer waits for R): a timer tick while the startup or R review
was still reading the SSH config started a new round, the review's result was
then dropped as stale, and a vanished alias never showed Alias not found.
"""

import asyncio
import platform
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import app as app_module
from ssh_workbench.aliases import AliasMemory, AliasRecord, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="old-host")

RECORD = AliasRecord("192.0.2.10", "dev", 22)
SAME = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
LAB = Machine("lab", "Lab", addresses=("192.0.2.50",))


class FakeChecker:
    """Stands in for ssh -G and the port check; records both."""

    def __init__(self, targets: dict[str, AliasTarget | None]) -> None:
        self.targets = dict(targets)
        self.resolved: list[str] = []
        self.checked: list[tuple[str, int]] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        return self.targets.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        self.checked.append((host, port))
        return host == "192.0.2.10"


def state_file(machine_file: Path) -> Path:
    return state_path(machine_file, platform.node())


def workspace(
    folder: Path,
    patch: pytest.MonkeyPatch,
    machines: tuple[Machine, ...],
    hosts: list[str],
    state: AliasMemory,
) -> tuple[Path, str]:
    """A fictional SSH folder with `hosts`, a machine file and a state file."""
    ssh = folder / "ssh"
    ssh.mkdir()
    (ssh / "config").write_text(
        "".join(f"Host {name}\n    HostName 192.0.2.10\n" for name in hosts),
        encoding="utf-8",
    )
    patch.setenv("SSH_WORKBENCH_SSH_DIR", str(ssh))
    path = folder / "machines.toml"
    text = format_machines(machines)
    path.write_text(text, encoding="utf-8")
    state_file(path).write_text(format_state(state, platform.node()), encoding="utf-8")
    return path, text


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


def settled(app: SSHWorkbenchApp) -> bool:
    states = symbols(app)
    return bool(states) and State.CHECKING not in states


# The same wait as tests/support.py, kept here so this file also runs on trees
# from before support.py existed.
async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause()


# At the last run old-host was a literal Host name pointing at RECORD.
PREVIOUS = AliasMemory(("old-host",), {"old-host": RECORD}, {})

# What happens while the review reads the SSH config: timer ticks and turns of
# the event loop, at least one tick.
EVENTS = st.lists(st.sampled_from(["tick", "pause"]), min_size=1, max_size=5).filter(
    lambda events: "tick" in events
)


# Each example runs the app headless; the gate draws a few event orders.
@settings(max_examples=2)
@given(EVENTS, st.booleans())
async def test_timer_ticks_during_the_review_keep_its_result(
    events: list[str], renamed: bool
) -> None:
    release = threading.Event()
    started: list[threading.Thread] = []
    read = app_module.host_names
    reads: list[Path] = []

    def held_host_names(folder: Path, *args, **kwargs) -> list[str]:
        reads.append(folder)
        assert release.wait(10)
        return read(folder, *args, **kwargs)

    def thread(*args, **kwargs) -> threading.Thread:
        started.append(threading.Thread(*args, **kwargs))
        return started[-1]

    machines = (GARDEN, LAB)
    # old-host vanished; new-host, if listed, is the one name it may have become.
    hosts = ["new-host"] if renamed else ["hop-host"]
    checker = FakeChecker({"new-host": SAME})
    try:
        with (
            tempfile.TemporaryDirectory() as folder,
            pytest.MonkeyPatch.context() as patch,
        ):
            path, text = workspace(Path(folder), patch, machines, hosts, PREVIOUS)
            patch.setattr(app_module, "host_names", held_host_names)
            patch.setattr(app_module, "Thread", thread)
            app = SSHWorkbenchApp(
                machines, config_path=path, file_text=text, checker=checker
            )
            async with app.run_test() as pilot:
                await wait_for(
                    pilot, lambda: reads and symbols(app)[1:] == [State.OFFLINE]
                )
                for event in events:
                    if event == "tick":
                        app._timer_round()
                    else:
                        await pilot.pause()
                release.set()
                await wait_for(
                    pilot,
                    lambda: (
                        not any(item.is_alive() for item in started) and settled(app)
                    ),
                )
                reviewed = symbols(app)
                status = str(app.query_one("#machine-status").content)

                # Once the review is in, the timer checks again.
                before = len(checker.checked)
                app._timer_round()
                await wait_for(
                    pilot, lambda: len(checker.checked) > before and settled(app)
                )
                ticked = symbols(app)
        # Checked once the app has closed, so a failure leaves no app running.
        assert reviewed == [State.NOT_FOUND, State.OFFLINE]
        assert ("became new-host" in status) == renamed
        assert ticked == [State.NOT_FOUND, State.OFFLINE]
    finally:
        release.set()
