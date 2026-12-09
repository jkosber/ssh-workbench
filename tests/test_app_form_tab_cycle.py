"""Tab in the machine form goes from the last button back to the first field.

The scrolling fields container is not a Tab stop of its own: Tab from Cancel
reaches the id field, and Page Down from a field still scrolls the fields on
a small terminal. Fictional machines in tmp_path only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual.widgets import RadioButton

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

STUDIO = Machine(
    "studio",
    "Studio",
    user="dev",
    addresses=("studio.example.com", "192.0.2.40"),
    port=2222,
    key="~/.ssh/id_ed25519_studio",
)


def saved_app(tmp_path: Path) -> SSHWorkbenchApp:
    path = tmp_path / "machines.toml"
    text = format_machines((STUDIO,))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


@pytest.mark.parametrize("state", ["add", "direct", "edit"])
async def test_tab_from_cancel_reaches_the_first_field(
    tmp_path: Path, state: str
) -> None:
    app = saved_app(tmp_path)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("e" if state == "edit" else "a")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        form = app.screen
        if state == "direct":
            form.query_one("#kind-direct", RadioButton).value = True
        await pilot.pause()
        form.query_one("#form-cancel").focus()
        await pilot.pause()
        await pilot.press("tab")
        assert app.focused is not None
        assert app.focused.id == "form-id"


async def test_page_down_from_a_field_scrolls_the_fields_at_40x16(
    tmp_path: Path,
) -> None:
    app = saved_app(tmp_path)
    async with app.run_test(size=(40, 16)) as pilot:
        await pilot.press("e")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        await pilot.pause()
        form = app.screen
        fields = form.query_one("#form-fields")
        assert fields.max_scroll_y > 0
        assert app.focused is form.query_one("#form-id")
        fields.scroll_home(animate=False)
        await pilot.pause()
        assert fields.scroll_y == 0
        await pilot.press("pagedown")
        await wait_for(pilot, lambda: fields.scroll_y > 0)
        assert fields.scroll_y > 0
