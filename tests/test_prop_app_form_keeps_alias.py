"""Property: saving a machine from the form keeps its alias, even one no
longer listed, and only that one.

Fix 044cd86 (E keeps an alias): a machine whose alias had vanished from the SSH
config stayed Alias not found after E and save, and its record stayed in the
state file, so the next review flagged it again.
"""

import asyncio
import platform
import tempfile
from itertools import product
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.widgets import ListView

from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    load_state,
    state_path,
)
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import MachineForm
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

ALIASES = ("old-a", "old-b", "old-c")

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


def scenarios() -> list[tuple[tuple[bool, ...], int]]:
    """Which of three alias machines vanished from the SSH config, and the
    missing one saved; the first has a missing, a listed and a kept alias."""
    found = [
        (missing, chosen)
        for missing in product((True, False), repeat=len(ALIASES))
        for chosen, gone in enumerate(missing)
        if gone
    ]
    first = ((True, True, False), 1)
    return [first, *(item for item in found if item != first)]


# Each example runs the app headless through startup, the form and a save,
# about two seconds on a loaded machine, so every run takes the first scenario
# only; without this line --hypothesis-profile=explore runs all twelve.
@settings(max_examples=1)
@given(st.sampled_from(scenarios()))
async def test_saving_a_missing_machine_keeps_only_its_alias(scenario) -> None:
    missing, chosen = scenario
    aliases = ALIASES
    machines = (
        *(
            Machine(f"box-{i}", f"Box {i}", alias=alias)
            for i, alias in enumerate(aliases)
        ),
        LAB,
    )
    listed = [alias for alias, gone in zip(aliases, missing, strict=True) if not gone]
    still_missing = {i for i, gone in enumerate(missing) if gone and i != chosen}
    previous = AliasMemory(aliases, {alias: RECORD for alias in aliases}, {})
    # ssh -G still resolves every alias, listed in the config or not.
    checker = FakeChecker({alias: SAME for alias in aliases})
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        path, text = workspace(
            Path(folder), patch, machines, [*listed, "hop-host"], previous
        )
        app = SSHWorkbenchApp(
            machines, config_path=path, file_text=text, checker=checker
        )
        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: settled(app))
            at_start = symbols(app)

            app.query_one(ListView).index = chosen
            await pilot.press("e")
            await wait_for(
                pilot,
                lambda: isinstance(app.screen, MachineForm) and app.screen.is_mounted,
            )
            before = len(checker.checked)
            await pilot.press("ctrl+s")
            # The save rebuilds the panes and checks every machine again.
            await wait_for(
                pilot,
                lambda: (
                    len(app.screen_stack) == 1
                    and len(checker.checked) > before
                    and settled(app)
                ),
            )
            after_save = symbols(app)
            saved = load_state(state_file(path), platform.node())

    # Checked once the app has closed, so a failure leaves no app running.
    assert [state is State.NOT_FOUND for state in at_start[: len(aliases)]] == list(
        missing
    )
    assert after_save[chosen] is not State.NOT_FOUND
    assert {
        i for i in range(len(aliases)) if after_save[i] is State.NOT_FOUND
    } == still_missing
    assert saved is not None
    assert set(saved.records) == set(aliases) - {aliases[chosen]}
