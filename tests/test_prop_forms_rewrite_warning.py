"""The form warns that a save drops comments whenever the file on disk has
them at the moment of the save, not only when the form opened.

Regression class for 82b586f: the warning was decided when the form opened, so
comments or blank lines another program added while the form was open were
dropped without a warning, and a refused save left the form armed so the next
Ctrl+S wrote without warning again. For any order of outside edits (comments,
blank lines, plain rewrites) and Ctrl+S presses, every write over a file that is
not in Workbench's own format comes right after a press that showed the warning,
and pressing Ctrl+S with no further outside edit always ends in a save.
"""

import asyncio
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.widgets import Input

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


# Keys go in with App.simulate_key and each step waits on its condition.
# pilot.press and pilot.pause() wait for an idle CPU after every event, which
# on a busy machine costs a third of a second a call.
async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause(0.005)


def showing(app, kind) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def machine(identifier: str) -> Machine:
    return Machine(identifier, identifier.title(), alias=f"{identifier}-host")


async def open_add_form(app: SSHWorkbenchApp, pilot) -> MachineForm:
    # Actions stay off until the list is ready; a key before then does nothing.
    await wait_for(pilot, lambda: app.check_action("add", ()) is True)
    app.simulate_key("a")
    await wait_for(pilot, lambda: showing(app, MachineForm))
    return app.screen


POOL = ("garden", "studio", "lab", "mint")
WARNING = "Saving rewrites the file without its comments"
COMMENT = st.text(
    alphabet=st.characters(
        min_codepoint=0x20, max_codepoint=0x2FF, exclude_categories=("Cc",)
    ),
    max_size=12,
)


def decorated(text: str, extra: str, position: int) -> str:
    lines = text.splitlines(keepends=True)
    lines.insert(position % (len(lines) + 1), extra)
    return "".join(lines)


EDITS = st.one_of(
    st.tuples(st.just("save")),
    st.tuples(st.just("comment"), COMMENT, st.integers(0, 40)),
    st.tuples(st.just("blank"), st.integers(0, 40)),
    st.tuples(st.just("plain"), st.lists(st.sampled_from(POOL), unique=True)),
)


def outside_text(edit, on_disk: str) -> str:
    plain = format_machines(parse_machines(on_disk))
    if edit[0] == "comment":
        return decorated(plain, f"# {edit[1]}\n", edit[2])
    if edit[0] == "blank":
        return decorated(plain, "\n", edit[1])
    return format_machines([machine(m) for m in edit[1]])


@settings(max_examples=5)
@given(commented=st.booleans(), steps=st.lists(EDITS, max_size=6))
async def test_every_write_over_comments_follows_the_warning(
    commented: bool, steps
) -> None:
    text = format_machines([machine(m) for m in POOL[:3]])
    if commented:
        text = "# kept by hand\n" + text
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "machines.toml"
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            form = await open_add_form(app, pilot)
            form.query_one("#form-id", Input).value = "web"
            form.query_one("#form-name", Input).value = "Web"
            form.query_one("#form-alias", Input).value = "web-host"
            shown = ""
            # The steps, then Ctrl+S until the save goes through. Four presses at
            # most: a warning about the loaded file, a refusal because the file
            # changed, a warning about the new file, the save.
            for edit in [*steps, *[("save",)] * 4]:
                if edit[0] != "save":
                    on_disk = path.read_text(encoding="utf-8")
                    path.write_text(outside_text(edit, on_disk), encoding="utf-8")
                    continue
                before = path.read_text(encoding="utf-8")
                await form.run_action("save")
                if path.read_text(encoding="utf-8") != before:
                    if before != format_machines(parse_machines(before)):
                        assert shown.startswith(WARNING)
                    break
                shown = str(form.query_one("#form-message").content)
            else:
                pytest.fail(f"four presses did not save; the form says {shown!r}")
            await wait_for(pilot, lambda: len(app.screen_stack) == 1)
            assert [m.id for m in parse_machines(path.read_text("utf-8"))][-1] == "web"
