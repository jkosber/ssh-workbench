"""A failed startup review keeps the state file's bytes when the round
changes nothing in it (D15, roadmap backlog from Task 21).

The review keeps the saved state it loaded, so a save that keeps a missing
alias reaches the state file; a round that changes nothing writes nothing.
The fictional state file is written with CRLF line ends, which Workbench never
writes, so a rewrite with the same content shows. Fictional SSH folder,
machines and checker in tmp_path.
"""

import platform
from pathlib import Path

import pytest
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.aliases import AliasMemory, AliasRecord, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

RECORD = AliasRecord("192.0.2.10", "dev", 22)
SAME = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
MACHINES = (
    Machine("garden", "Garden", alias="old-host"),
    Machine("spare", "Spare", alias="spare-host"),
    Machine("lab", "Lab", addresses=("192.0.2.50",)),
)


class Checker:
    def resolve_alias(self, alias: str) -> AliasTarget | None:
        return SAME

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def broken_host_names(folder: Path, skip: Path | None = None) -> list[str]:
    raise RuntimeError("fictional failure")


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


async def test_a_failed_startup_review_writes_no_unchanged_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    (folder / "config").write_bytes(b"Host spare-host\n")
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    monkeypatch.setattr(app_module, "host_names", broken_host_names)
    path = tmp_path / "machines.toml"
    text = format_machines(MACHINES)
    path.write_bytes(text.encode("utf-8"))
    computer = platform.node()
    # old-host was missing at the last run; spare-host was listed.
    memory = AliasMemory(
        ("spare-host", "hop-host"),
        {"old-host": RECORD, "spare-host": RECORD},
        {"old-host": ("old-host", "hop-host")},
    )
    state = state_path(path, computer)
    saved = format_state(memory, computer).replace("\n", "\r\n").encode("utf-8")
    state.write_bytes(saved)
    app = SSHWorkbenchApp(MACHINES, config_path=path, file_text=text, checker=Checker())

    async with app.run_test() as pilot:
        await wait_for(
            pilot, lambda: symbols(app) and State.CHECKING not in symbols(app)
        )
        assert symbols(app) == [State.NOT_FOUND, State.ONLINE, State.OFFLINE]
        assert not app._resolving

    assert state.read_bytes() == saved
