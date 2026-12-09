"""After a failed startup review, keeping a missing alias with a form save
reaches the state file, so the next R does not mark it missing again (roadmap
backlog, from Task 21).
"""

import platform
from pathlib import Path

import pytest
from support import wait_for
from textual.widgets import ListView

from ssh_workbench import app as app_module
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

ALIAS = "alpha-host"
TARGET = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
MACHINES = (
    Machine("alpha", "Alpha", alias=ALIAS),
    Machine("lab", "Lab", addresses=("192.0.2.50",)),
)


class Checker:
    def resolve_alias(self, alias: str) -> AliasTarget | None:
        return TARGET

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


async def test_a_kept_alias_after_a_failed_review_stays_kept_after_r(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    (folder / "config").write_text(
        "Host other-host\n    HostName 192.0.2.20\n", encoding="utf-8"
    )
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    path = tmp_path / "machines.toml"
    text = format_machines(MACHINES)
    path.write_text(text, encoding="utf-8")
    computer = platform.node()
    state = state_path(path, computer)
    # The saved state lists the alias as missing since the last run.
    state.write_text(
        format_state(
            AliasMemory(
                ("other-host",),
                {ALIAS: AliasRecord("192.0.2.10", "dev", 22)},
                {ALIAS: (ALIAS,)},
            ),
            computer,
        ),
        encoding="utf-8",
    )
    # The startup review fails reading the SSH config; later ones succeed.
    real_host_names = app_module.host_names
    calls: list[int] = []

    def failing_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("fictional failure")
        return real_host_names(*args, **kwargs)

    monkeypatch.setattr(app_module, "host_names", failing_once)
    app = SSHWorkbenchApp(MACHINES, config_path=path, file_text=text, checker=Checker())
    async with app.run_test() as pilot:
        await wait_for(pilot, lambda: symbols(app) == [State.NOT_FOUND, State.OFFLINE])
        await wait_for(pilot, lambda: app.check_action("refresh", ()) is True)

        # E and save keep the alias.
        app.query_one(ListView).index = 0
        await pilot.press("e")
        await wait_for(
            pilot, lambda: isinstance(app.screen, MachineForm) and app.screen.is_mounted
        )
        await pilot.press("ctrl+s")
        await wait_for(
            pilot,
            lambda: (
                len(app.screen_stack) == 1
                and not app._rebuilding
                and State.CHECKING not in symbols(app)
            ),
        )
        saved = load_state(state, computer)

        await wait_for(pilot, lambda: app.check_action("refresh", ()) is True)
        rounds = app._round
        app.action_refresh()
        await wait_for(
            pilot,
            lambda: (
                app._round > rounds
                and not app._reviewing
                and State.CHECKING not in symbols(app)
            ),
        )
        after_r = symbols(app)

    assert saved is not None
    assert (saved.records, saved.baselines) == ({}, {})
    assert after_r == [State.ONLINE, State.OFFLINE]
