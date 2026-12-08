"""Property: when an error row's layout reaches the screen only after the
form's queued scroll has run, the focused field still ends in view, for any
field that gains the error, any focused field and any small terminal (commit
6aade89). Fictional machines and SSH folders in a temporary folder only.

The order is forced as in tests/test_form_look.py: once armed, layout requests
from the form's fields wait until the screen has run its queued callbacks with
an error row among the held widgets. Patches only Textual."""

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Input, Static, TextArea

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
# The fields of FULL's form, top to bottom, with values the form refuses.
REFUSED = {
    "id": ("", "garden"),
    "name": ("",),
    "addresses": ("", " , "),
    "port": ("x9", "70000", "0"),
    "links": ("Docs", "Docs https://example.com/docs\nWiki"),
}
# What can hold the focus, top to bottom.
FOCUS = (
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
# Smallest first: 30x12 up to 80x20, where the fields scroll.
SMALL_FIRST = st.tuples(
    st.integers(0, 50).map(lambda extra: 30 + extra),
    st.integers(0, 8).map(lambda extra: 12 + extra),
)


class HeldLayouts:
    """Layout requests from the form's fields, held back once armed, and how
    many were let through."""

    def __init__(self) -> None:
        self.armed = False
        self.held: list[Widget] = []
        self.released = 0


@contextmanager
def scroll_before_error_layout() -> Iterator[HeldLayouts]:
    """Force the order a CI runner hit: the screen runs the callbacks queued
    with call_after_refresh before an error row's layout reaches it."""
    for owner, name in (
        (Widget, "_check_refresh"),
        (Screen, "_invoke_and_clear_callbacks"),
    ):
        if not callable(getattr(owner, name, None)):
            pytest.fail(
                f"Textual has no {owner.__name__}.{name}: this test's hook on the "
                "refresh order is gone and must be rewritten for this Textual"
            )
    layouts = HeldLayouts()
    check_refresh = Widget._check_refresh
    run_callbacks = Screen._invoke_and_clear_callbacks

    def hold(self: Widget) -> None:
        if (
            layouts.armed
            and self._layout_required
            and any(node.id == "form-fields" for node in self.ancestors_with_self)
        ):
            if self not in layouts.held:
                layouts.held.append(self)
            return
        check_refresh(self)

    async def run_then_release(self: Screen) -> None:
        pending = bool(self._callbacks)
        await run_callbacks(self)
        if pending or not any(w.has_class("form-error") for w in layouts.held):
            return
        released = list(layouts.held)
        layouts.armed = False
        layouts.held.clear()
        layouts.released += len(released)
        for widget in released:
            check_refresh(widget)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Widget, "_check_refresh", hold)
        patch.setattr(Screen, "_invoke_and_clear_callbacks", run_then_release)
        yield layouts


def started(folder: Path) -> SSHWorkbenchApp:
    ssh = folder / "fictional-ssh"
    ssh.mkdir()
    (ssh / "config").write_text(
        "Host garden-host\nHost lab-host\nHost web-host\n", encoding="utf-8"
    )
    path = folder / "machines.toml"
    text = format_machines((FULL, GARDEN))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


@st.composite
def edits(draw: st.DrawFn) -> tuple[str, str, str]:
    """A field and a value the form refuses, and another widget to focus. The
    field is drawn from the top and the focus from the bottom, so the example
    Hypothesis shrinks toward has the error row above the focused field."""
    fields = list(REFUSED)
    field = draw(st.sampled_from(fields))
    value = draw(st.sampled_from(REFUSED[field]))
    others = [selector for selector in FOCUS if selector != f"#form-{field}"]
    focus = draw(st.integers(0, len(others) - 1).map(lambda up: others[-1 - up]))
    return field, value, focus


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(edit=edits(), size=SMALL_FIRST)
async def test_a_late_error_layout_keeps_the_focused_field_in_view(
    edit: tuple[str, str, str], size: tuple[int, int]
) -> None:
    field, value, focus = edit
    with (
        tempfile.TemporaryDirectory() as name,
        pytest.MonkeyPatch.context() as env,
        scroll_before_error_layout() as layouts,
    ):
        folder = Path(name)
        app = started(folder)
        env.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "fictional-ssh"))
        async with app.run_test(size=size) as pilot:
            await pilot.press("e")
            await wait_for(pilot, lambda: showing(app, MachineForm))
            form = app.screen
            assert form.query_one("#form-id", Input).value == FULL.id
            target = form.query_one(focus)
            target.focus()
            await wait_for(pilot, lambda: app.focused is target)
            for _ in range(4):
                await pilot.pause()
            layouts.armed = True
            if field == "links":
                form.query_one("#form-links", TextArea).text = value
            else:
                form.query_one(f"#form-{field}", Input).value = value
            error = form.query_one(f"#form-{field}-error", Static)
            await wait_for(pilot, lambda: error.region.height > 0)
            assert layouts.released, (
                "no layout of the form's fields was held: Textual's refresh path "
                "changed and this test no longer forces the order it checks"
            )
            for _ in range(4):
                await pilot.pause()
            fields = form.query_one("#form-fields")
            assert app.focused is target
            assert fields.region.contains_region(target.region), (size, target.region)
