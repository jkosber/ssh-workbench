"""A radio set's highlight starts on its filled ring.

Editing a direct machine fills the form's Direct ring; Space on the connection
row then keeps it, as it would on any filled ring. Before, the highlight sat
on the first ring, SSH alias, whichever was filled, and Space switched the
form to an alias machine. Fictional machines in tmp_path only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual.app import App, ComposeResult
from textual.widgets import RadioButton

from ssh_workbench import forms
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm, Ring

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

STUDIO = Machine("studio", "Studio", user="dev", addresses=("192.0.2.40",))


def filled_and_highlighted(rings) -> list[tuple[str | None, bool, bool]]:
    return [
        (ring.id, ring.value, ring.has_class("-selected"))
        for ring in rings.query(RadioButton)
    ]


async def test_editing_a_direct_machine_highlights_its_ring(tmp_path: Path) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((STUDIO,))
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("e")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        await pilot.pause()
        form = app.screen
        rings = form.query_one("#form-kind")
        await pilot.press("tab", "tab")
        assert app.focused is rings
        assert filled_and_highlighted(rings) == [
            ("kind-alias", False, False),
            ("kind-direct", True, True),
        ]
        await pilot.press("space")
        await pilot.pause()
        assert form.query_one("#kind-direct", RadioButton).value
        assert not form.query_one("#kind-alias", RadioButton).value
        assert form.query_one("#direct-fields").display
        assert not form.query_one("#alias-fields").display
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
    assert path.read_text(encoding="utf-8") == text


async def test_rings_highlight_the_filled_ring_on_mount() -> None:
    class Small(App[None]):
        def compose(self) -> ComposeResult:
            yield forms.Rings(Ring("a", id="a"), Ring("b", value=True, id="b"))

    app = Small()
    async with app.run_test() as pilot:
        rings = app.query_one(forms.Rings)
        rings.focus()
        await pilot.pause()
        assert filled_and_highlighted(rings) == [("a", False, False), ("b", True, True)]
        await pilot.press("space")
        await pilot.pause()
        assert filled_and_highlighted(rings) == [("a", False, False), ("b", True, True)]
