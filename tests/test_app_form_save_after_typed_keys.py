"""Ctrl+S in the machine form saves what the keys before it typed.

One console read can hand Textual several keys back to back. Characters typed
into a field that arrive before Ctrl+S have reached the field by the time
Ctrl+S is handled, so the save writes them. A key after Ctrl+S does not stop
the save, and Escape before it saves nothing. Fictional machines in tmp_path
only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual import events
from textual.widgets import Input

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="garden-host")
WEB = Machine("web", "Web", alias="web-host")
# What a terminal sends for each key that is not a printable character.
CHARACTERS = {"escape": "\x1b", "ctrl+s": "\x13", "ctrl+q": "\x11"}


@pytest.mark.parametrize(
    ("keys", "saved"),
    [
        (["w", "e", "b", "ctrl+s"], [GARDEN, WEB]),
        (["w", "e", "b", "ctrl+s", "escape"], [GARDEN, WEB]),
        (["w", "e", "b", "ctrl+s", "ctrl+q"], [GARDEN, WEB]),
        (["w", "e", "b", "escape", "ctrl+s"], [GARDEN]),
    ],
    ids=[
        "typed id",
        "escape after ctrl+s",
        "ctrl+q after ctrl+s",
        "escape before ctrl+s",
    ],
)
async def test_ctrl_s_saves_what_the_keys_before_it_typed(
    tmp_path: Path, keys: list[str], saved: list[Machine]
) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    async with app.run_test() as pilot:
        await pilot.press("a")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        form = app.screen
        form.query_one("#form-name", Input).value = "Web"
        form.query_one("#form-alias", Input).value = "web-host"
        await pilot.pause()
        assert app.focused is form.query_one("#form-id", Input)
        for key in keys:
            app.post_message(events.Key(key, CHARACTERS.get(key, key)))
        # Every key has been handled once the id holds the typed characters
        # and the form has closed or tried to save, or once the app has quit.
        typed = form.query_one("#form-id", Input)
        await wait_for(
            pilot,
            lambda: (
                not app.is_running
                or (
                    typed.value == "web"
                    and (len(app.screen_stack) == 1 or form._attempted)
                )
            ),
        )
        running = app.is_running
        if running:
            await pilot.pause()
    assert parse_machines(path.read_text(encoding="utf-8")) == saved
    assert running is ("ctrl+q" not in keys)
