"""Properties: the machine form keeps its focused field in view on a small
terminal, after a failed save moves the focus to the field with the error and
after any resize (commit c2bd906). Fictional machines and SSH folders in a
temporary folder only.

The strategies draw from the whole range, ordered so that the example
Hypothesis shrinks toward is the order the fix is about: every field empty,
the last widget focused, the smallest terminal."""

import tempfile
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import Input, RadioButton, Static, TextArea

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Link, Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

FULL = Machine(
    "studio-box",
    "Studio box",
    user="studio",
    addresses=("studio-box.example.com", "192.0.2.40"),
    port=2222,
    key="~/.ssh/id_ed25519_studio_box",
    links=(Link("Dashboard", "https://192.0.2.40:8006"),),
)
GARDEN = Machine("garden", "Garden", alias="garden-host")
# Each field's values and whether the form accepts it. A value typed into a
# field shows its error at once; an empty field's error shows at the save.
VALUES = {
    "id": {"": False, "web-1": True, "studio-box": False},
    "name": {"": False, "Web one": True},
    "alias": {"": False, "web-host": True},
    "addresses": {"": False, "192.0.2.7": True, "192.0.2.7, web.example": True},
    "port": {"": True, "22": True, "x9": False, "70000": False},
    "links": {
        "": True,
        "Docs https://example.com/docs": True,
        "Docs": False,
        "Docs https://example.com/docs\nWiki": False,
    },
}
ALIAS_FIELDS = ("id", "name", "alias", "links")
DIRECT_FIELDS = ("id", "name", "addresses", "port", "links")
# What can hold the focus, top to bottom, for each connection kind.
ALIAS_FOCUS = ("#form-id", "#form-name", "#form-kind", "#form-alias", "#form-links")
DIRECT_FOCUS = (
    "#form-id",
    "#form-name",
    "#form-kind",
    "#form-addresses",
    "#form-user",
    "#form-port",
    "#form-key",
    "#form-export_alias",
    "#form-links",
)
# Smallest first: 30x12 up to 100x30.
SMALL_FIRST = st.tuples(
    st.integers(0, 70).map(lambda extra: 30 + extra),
    st.integers(0, 18).map(lambda extra: 12 + extra),
)
LARGE_FIRST = st.tuples(
    st.integers(0, 70).map(lambda less: 100 - less),
    st.integers(0, 18).map(lambda less: 30 - less),
)


def started(folder: Path) -> SSHWorkbenchApp:
    """A saved file holding FULL and GARDEN, and an SSH folder whose config
    names three hosts."""
    ssh = folder / "fictional-ssh"
    ssh.mkdir()
    (ssh / "config").write_text(
        "Host garden-host\nHost lab-host\nHost web-host\n", encoding="utf-8"
    )
    path = folder / "machines.toml"
    text = format_machines((FULL, GARDEN))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


async def open_form(app: SSHWorkbenchApp, pilot, key: str) -> MachineForm:
    await pilot.press(key)
    await wait_for(pilot, lambda: showing(app, MachineForm))
    form = app.screen
    await wait_for(pilot, lambda: app.focused is form.query_one("#form-id"))
    return form


async def settle(pilot) -> None:
    """Let the queued layouts and the callbacks after them run."""
    for _ in range(4):
        await pilot.pause()


def in_view(form: MachineForm) -> bool:
    """The focused widget lies whole inside the fields' scroll area."""
    focused = form.app.focused
    fields = form.query_one("#form-fields")
    return focused is not None and fields.region.contains_region(focused.region)


def from_bottom(choices: tuple[str, ...]) -> st.SearchStrategy[str]:
    """One of `choices`, the last one first."""
    return st.integers(0, len(choices) - 1).map(lambda up: choices[-1 - up])


@st.composite
def filled_forms(draw: st.DrawFn) -> tuple[bool, dict[str, str], str]:
    """A connection kind, a value for each of its fields with at least one the
    form refuses, and the widget focused before the save."""
    direct = draw(st.booleans())
    fields = DIRECT_FIELDS if direct else ALIAS_FIELDS
    values = {field: draw(st.sampled_from(list(VALUES[field]))) for field in fields}
    assume(not all(VALUES[field][value] for field, value in values.items()))
    focus = draw(from_bottom(DIRECT_FOCUS if direct else ALIAS_FOCUS))
    return direct, values, focus


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(filled=filled_forms(), size=SMALL_FIRST)
async def test_a_failed_save_shows_the_field_it_focuses(
    filled: tuple[bool, dict[str, str], str], size: tuple[int, int]
) -> None:
    direct, values, focus = filled
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as env:
        folder = Path(name)
        app = started(folder)
        env.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "fictional-ssh"))
        async with app.run_test(size=size) as pilot:
            form = await open_form(app, pilot, "a")
            if direct:
                form.query_one("#kind-direct", RadioButton).value = True
                await wait_for(pilot, lambda: form.query_one("#direct-fields").display)
            for field, value in values.items():
                if field == "links":
                    form.query_one("#form-links", TextArea).text = value
                else:
                    form.query_one(f"#form-{field}", Input).value = value
            target = form.query_one(focus)
            target.focus()
            await wait_for(pilot, lambda: app.focused is target)
            await settle(pilot)
            await pilot.press("ctrl+s")
            # The save is refused: an error row shows, and the focus is on
            # the field it belongs to.
            await wait_for(
                pilot,
                lambda: any(
                    error.display
                    and app.focused is not None
                    and error.parent is app.focused.parent
                    for error in form.query(".form-error").results(Static)
                ),
            )
            await settle(pilot)
            assert showing(app, MachineForm)
            assert in_view(form), (app.focused, app.focused.region)


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    key=st.sampled_from("ea"),
    direct=st.booleans(),
    focus=st.data(),
    first=LARGE_FIRST,
    then=st.lists(SMALL_FIRST, min_size=1, max_size=2),
)
async def test_resizing_keeps_the_focused_field_in_view(
    key: str,
    direct: bool,
    focus: st.DataObject,
    first: tuple[int, int],
    then: list[tuple[int, int]],
) -> None:
    choices = DIRECT_FOCUS if direct else ALIAS_FOCUS
    selector = focus.draw(from_bottom(choices), label="focus")
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as env:
        folder = Path(name)
        app = started(folder)
        env.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "fictional-ssh"))
        async with app.run_test(size=first) as pilot:
            # "e" edits FULL, a direct machine; "a" starts on an alias.
            form = await open_form(app, pilot, key)
            kind = "#kind-direct" if direct else "#kind-alias"
            form.query_one(kind, RadioButton).value = True
            await wait_for(
                pilot, lambda: form.query_one("#direct-fields").display == direct
            )
            target = form.query_one(selector)
            target.focus()
            await wait_for(pilot, lambda: app.focused is target)
            await settle(pilot)
            assert in_view(form)
            for width, height in then:
                await pilot.resize_terminal(width, height)
                await wait_for(pilot, lambda: form.size == (width, height))
                await settle(pilot)
                assert app.focused is target
                assert in_view(form), ((width, height), target.region)
