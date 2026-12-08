"""Q right after the key that saves quits once the machine file is written.

One console read can hand Textual several keys back to back. A Q or q that
arrives right after Y in the delete question, or right after Ctrl+S in the
machine form, quits Workbench once that delete or save has written the file,
as it does one key at a time. A letter after Ctrl+S is not typed into the
closed form. Fictional machines in tmp_path only.
"""

from pathlib import Path
from unittest.mock import Mock

import pytest
from support import showing, wait_for
from textual import events
from textual.widgets import Input, ListView

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="garden-host")
WEB = Machine("web", "Web", alias="web-host")
# What a terminal sends for each key that is not a printable character.
CHARACTERS = {"ctrl+s": "\x13"}


def counted_saves(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The real save, counted."""
    saves = Mock(wraps=app_module.save_machines)
    monkeypatch.setattr(app_module, "save_machines", saves)
    return saves


def settled(app: SSHWorkbenchApp, old_list: ListView | None) -> bool:
    """The app is quitting, or the list the save rebuilt is on screen."""
    if app.return_code is not None:
        return True
    return not app._rebuilding and app._machine_list() not in (None, old_list)


@pytest.mark.parametrize("quit_key", ["q", "Q"])
async def test_q_after_y_quits_once_the_delete_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, quit_key: str
) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN, WEB))
    path.write_text(text, encoding="utf-8")
    saves = counted_saves(monkeypatch)
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    async with app.run_test() as pilot:
        old_list = app._machine_list()
        await pilot.press("x")
        await wait_for(pilot, lambda: showing(app, ConfirmDelete))
        for key in ["y", quit_key]:
            app.post_message(events.Key(key, key))
        await wait_for(pilot, lambda: settled(app, old_list))
        quitting = app.return_code
    assert quitting == 0
    assert saves.call_count == 1
    assert parse_machines(path.read_text(encoding="utf-8")) == [WEB]


@pytest.mark.parametrize(
    ("after", "quits"),
    [("q", True), ("Q", True), ("e", False), ("E", False)],
    ids=["q", "Q", "e", "E"],
)
async def test_a_key_after_ctrl_s_is_handled_after_the_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: str, quits: bool
) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    saves = counted_saves(monkeypatch)
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    async with app.run_test() as pilot:
        old_list = app._machine_list()
        await pilot.press("a")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        form = app.screen
        form.query_one("#form-name", Input).value = "Web"
        form.query_one("#form-alias", Input).value = "web-host"
        await pilot.pause()
        assert app.focused is form.query_one("#form-id", Input)
        for key in ["w", "e", "b", "ctrl+s", after]:
            app.post_message(events.Key(key, CHARACTERS.get(key, key)))
        # A save that failed leaves the form open with its error.
        await wait_for(
            pilot,
            lambda: settled(app, old_list) or (form._attempted and app.screen is form),
        )
        quitting = app.return_code
        # Neither typed nor opened anything: the browser is the only screen.
        screens = 1 if quitting is not None else len(app.screen_stack)
    assert (quitting == 0, screens) == (quits, 1)
    assert saves.call_count == 1
    assert parse_machines(path.read_text(encoding="utf-8")) == [GARDEN, WEB]
