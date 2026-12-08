"""Ctrl+S, Escape and Ctrl+Q reach the machine form's own actions from every
widget of the form, and keys bound in the browser do nothing there.

Typed one key at a time with each widget of both kinds of form focused: Ctrl+S
tries to save (a used id is refused under its field), the browser's letters and
? neither close the form nor run a browser action, Escape closes the form and
Ctrl+Q quits, and none of them writes anything. Fictional machines in tmp_path
only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual.widgets import Input, RadioButton, Static

from ssh_workbench.app import HelpPanel, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="garden-host")
# Every widget of the form that takes the focus, by the kind of machine.
FOCUS = {
    "alias": ["fields", "id", "name", "kind", "alias", "links", "save", "cancel"],
    "direct": ["addresses", "user", "port", "key", "export_alias"],
}
BROWSER_KEYS = ["c", "u", "o", "a", "e", "x", "k", "r", "question_mark", "q", "Q"]


def saved_app(tmp_path: Path) -> tuple[SSHWorkbenchApp, Path, str]:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    return app, path, text


async def open_form(app: SSHWorkbenchApp, pilot, kind: str) -> MachineForm:
    """The add form of the given kind, filled in with an id already in use."""
    await pilot.press("a")
    await wait_for(pilot, lambda: showing(app, MachineForm))
    form = app.screen
    if kind == "direct":
        form.query_one("#kind-direct", RadioButton).value = True
        form.query_one("#form-addresses", Input).value = "192.0.2.70"
    else:
        form.query_one("#form-alias", Input).value = "web-host"
    form.query_one("#form-name", Input).value = "Web"
    form.query_one("#form-id", Input).value = "garden"
    await pilot.pause()
    return form


@pytest.mark.parametrize("kind", sorted(FOCUS))
async def test_ctrl_s_and_escape_reach_the_form_and_browser_keys_do_not(
    tmp_path: Path, kind: str
) -> None:
    app, path, text = saved_app(tmp_path)
    async with app.run_test() as pilot:
        for focus in FOCUS[kind]:
            form = await open_form(app, pilot, kind)
            target = form.query_one(f"#form-{focus}")
            error = form.query_one("#form-id-error", Static)

            target.focus()
            await pilot.press("ctrl+s")
            await wait_for(pilot, lambda: str(error.content) != "")
            assert str(error.content) == "already used by another machine", focus
            assert app.screen is form, focus

            target.focus()
            for key in BROWSER_KEYS:
                await pilot.press(key)
            await pilot.pause()
            assert app.is_running, focus
            assert app.screen is form and len(app.screen_stack) == 2, focus
            assert not app.screen_stack[0].query(HelpPanel), focus

            target.focus()
            await pilot.press("escape")
            await wait_for(pilot, lambda: len(app.screen_stack) == 1)
            await wait_for(pilot, lambda: app.focused is not None)
            assert app.is_running, focus
    assert path.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    ("kind", "focus"), [(kind, focus) for kind in FOCUS for focus in FOCUS[kind]]
)
async def test_ctrl_q_quits_from_every_widget_of_the_form(
    tmp_path: Path, kind: str, focus: str
) -> None:
    app, path, text = saved_app(tmp_path)
    async with app.run_test() as pilot:
        form = await open_form(app, pilot, kind)
        form.query_one(f"#form-{focus}").focus()
        await pilot.pause()
        await pilot.press("ctrl+q")
        assert not app.is_running
        assert app.return_code == 0
    assert path.read_text(encoding="utf-8") == text
