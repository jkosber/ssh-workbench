"""Ctrl+Q quits from every dialog the browser opens, whatever was typed first.

A modal screen stops Textual's binding chain, so the app's own Ctrl+Q never
runs there; each dialog repeats it. The guide promises Ctrl+Q quits in a form,
a question or a picker, and quitting writes nothing.
"""

import asyncio
import tempfile
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Link, Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

LINKED = Machine(
    "docs-box",
    "Docs box",
    alias="docs-host",
    links=(
        Link("Repository", "https://example.com/repo.git"),
        Link("Documentation", "https://example.com/docs"),
    ),
)
MACHINES = (
    Machine("garden", "Garden", alias="garden-host"),
    Machine("studio", "Studio", user="dev", addresses=("192.0.2.40",), port=2222),
    LINKED,
)

# Keys each dialog takes without closing or saving: no Escape, Enter, Ctrl+S,
# Y or N, and no Q in the picker, where Q itself quits.
FORM_KEYS = ["a", "q", "x", "Q", "7", "-", ".", "tab", "shift+tab", "backspace"]
FORM_KEYS += ["space", "left", "right", "home", "end", "up", "down"]
QUESTION_KEYS = ["a", "q", "x", "e", "c", "o", "k", "r", "tab", "up", "down"]
QUESTION_KEYS += ["space", "question_mark"]
PICKER_KEYS = ["up", "down", "tab", "shift+tab", "a", "x", "e", "c"]
DIALOGS = {
    # dialog: (key that opens it, keys typed into it)
    "add form": ("a", FORM_KEYS),
    "edit form": ("e", FORM_KEYS),
    "delete question": ("x", QUESTION_KEYS),
    "link picker": ("o", PICKER_KEYS),
}


@st.composite
def scenarios(draw: st.DrawFn) -> tuple[str, tuple[Machine, ...], int, list[str]]:
    dialog = draw(st.sampled_from(sorted(DIALOGS)))
    machines = tuple(draw(st.permutations(MACHINES)))
    if dialog == "link picker":
        row = machines.index(LINKED)
    else:
        row = draw(st.integers(0, len(machines) - 1))
    typed = draw(st.lists(st.sampled_from(DIALOGS[dialog][1]), max_size=4))
    return dialog, machines, row, typed


async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause()


def in_dialog(app: SSHWorkbenchApp) -> bool:
    return len(app.screen_stack) > 1 and app.screen.is_mounted


# Opening a form takes one to two seconds in the headless pilot, so the gate
# draws one scenario (the add form) and runs the delete question and the link
# picker as explicit examples; --hypothesis-profile=explore draws the rest.
@settings(max_examples=1)
@given(scenario=scenarios())
@example(scenario=("delete question", MACHINES, 1, ["q", "tab", "x"]))
@example(scenario=("link picker", MACHINES, 2, ["down", "tab", "x", "up"]))
async def test_ctrl_q_quits_from_any_dialog_and_writes_nothing(
    scenario: tuple[str, tuple[Machine, ...], int, list[str]],
) -> None:
    dialog, machines, row, typed = scenario
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        before = {item.name: item.read_bytes() for item in Path(folder).iterdir()}
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: app.focused is not None)
            for _ in range(row):
                await pilot.press("down")
            await pilot.press(DIALOGS[dialog][0])
            await wait_for(pilot, lambda: in_dialog(app))
            if dialog.endswith("form"):
                assert isinstance(app.screen, MachineForm)
            elif dialog == "delete question":
                assert isinstance(app.screen, ConfirmDelete)
            for key in typed:
                await pilot.press(key)
            # The typed keys neither closed the dialog nor quit the app.
            assert app.is_running and in_dialog(app)
            await pilot.press("ctrl+q")
            assert not app.is_running, f"Ctrl+Q left the app running in {dialog}"
            assert app.return_code == 0
        after = {item.name: item.read_bytes() for item in Path(folder).iterdir()}
        assert after == before
