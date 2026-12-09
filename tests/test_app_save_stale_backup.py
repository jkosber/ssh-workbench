"""A save whose backup cannot be replaced stands, and its result line says so
(roadmap backlog, from Task 9).

The fictional machine file's backup name, machines.toml.bak, is taken by a
folder that holds a file, so the previous backup can never be replaced. Each
save still writes the machine file and its result line ends with a note that
the backup holds an older copy; the next save works the same way.
"""

from pathlib import Path

import pytest
from support import TWO_MACHINES, showing, wait_for
from textual.widgets import Input, ListView, Static

from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

NOTE = "The backup machines.toml.bak could not be replaced; it holds an older copy."


def status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


def stale_backup(tmp_path: Path) -> tuple[SSHWorkbenchApp, Path, Path]:
    path = tmp_path / "machines.toml"
    text = format_machines(TWO_MACHINES)
    path.write_text(text, encoding="utf-8")
    backup = tmp_path / "machines.toml.bak"
    backup.mkdir()
    (backup / "kept.txt").write_text("older copy\n", encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    return app, path, backup


def refused(app: SSHWorkbenchApp) -> str:
    """The form's problem line, while the form is still open."""
    if not showing(app, MachineForm):
        return ""
    return str(app.screen.query_one("#form-message", Static).content)


def folder_is_unchanged(tmp_path: Path, backup: Path) -> bool:
    return sorted(item.name for item in tmp_path.iterdir()) == [
        "machines.toml",
        "machines.toml.bak",
    ] and [item.name for item in backup.iterdir()] == ["kept.txt"]


async def test_each_save_stands_and_says_the_backup_is_older(tmp_path: Path) -> None:
    app, path, backup = stale_backup(tmp_path)
    async with app.run_test() as pilot:
        for name in ("Studio box one", "Studio box two"):
            app.query_one(ListView).index = 1
            await pilot.press("e")
            await wait_for(pilot, lambda: showing(app, MachineForm))
            app.screen.query_one("#form-name", Input).value = name
            before = path.read_bytes()
            await pilot.press("ctrl+s")
            await wait_for(
                pilot,
                lambda: (
                    refused(app)
                    or (
                        len(app.screen_stack) == 1
                        and not app._rebuilding
                        and path.read_bytes() != before
                    )
                ),
            )
            assert (refused(app), status(app)) == (
                "",
                f"Saved machine 2: studio-box. {NOTE}",
            )
            saved = parse_machines(path.read_text(encoding="utf-8"))
            assert [machine.name for machine in saved] == ["Garden demo", name]
            assert folder_is_unchanged(tmp_path, backup)


async def test_a_delete_stands_and_says_the_backup_is_older(tmp_path: Path) -> None:
    app, path, backup = stale_backup(tmp_path)
    async with app.run_test() as pilot:
        app.query_one(ListView).index = 0
        await pilot.press("x")
        await wait_for(pilot, lambda: showing(app, ConfirmDelete))
        await pilot.press("y")
        await wait_for(
            pilot,
            lambda: len(app.screen_stack) == 1 and not app._rebuilding and status(app),
        )
        assert status(app) == f"Deleted machine 1: garden-demo. {NOTE}"
    assert parse_machines(path.read_text(encoding="utf-8")) == [TWO_MACHINES[1]]
    assert folder_is_unchanged(tmp_path, backup)
