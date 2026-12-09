"""Space presses the machine form's buttons, as Enter does.

Space on Save saves once and closes the form; Space on Cancel closes it and
writes nothing. A letter sent with the Space in one console read types into
no field, and an Enter or a second Space sent with it does not save again.
With the rewrite warning, the first Space shows the warning and a second one
saves. Fictional machines in tmp_path only.
"""

from contextlib import suppress
from pathlib import Path
from unittest.mock import Mock

import pytest
from support import showing, wait_for
from textual import events
from textual.widgets import Input, Static

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="garden-host")
WEB = Machine("web", "Web", alias="web-host")
FIELDS = {"#form-id": "web", "#form-name": "Web", "#form-alias": "web-host"}
CHARACTERS = {"space": " ", "enter": "\r"}
WARNING = "Saving rewrites the file without its comments"


def saved_app(tmp_path: Path, text: str) -> tuple[SSHWorkbenchApp, Path]:
    path = tmp_path / "machines.toml"
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    return app, path


async def open_filled_form(app: SSHWorkbenchApp, pilot) -> MachineForm:
    """The add form, filled in with WEB."""
    await pilot.press("a")
    await wait_for(pilot, lambda: showing(app, MachineForm))
    form = app.screen
    for selector, value in FIELDS.items():
        form.query_one(selector, Input).value = value
    await pilot.pause()
    return form


def counted_saves(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The real save, counted."""
    saves = Mock(wraps=app_module.save_machines)
    monkeypatch.setattr(app_module, "save_machines", saves)
    return saves


def field_inputs(form: MachineForm) -> dict[str, Input]:
    """The form's inputs, held so their values can be read after it closes."""
    return {selector: form.query_one(selector, Input) for selector in FIELDS}


def values(inputs: dict[str, Input]) -> dict[str, str]:
    return {selector: widget.value for selector, widget in inputs.items()}


@pytest.mark.parametrize(
    ("button", "keys", "saved"),
    [
        ("save", ["space"], [GARDEN, WEB]),
        ("save", ["space", "w"], [GARDEN, WEB]),
        ("save", ["w", "space"], [GARDEN, WEB]),
        ("save", ["space", "enter"], [GARDEN, WEB]),
        ("save", ["space", "space"], [GARDEN, WEB]),
        ("cancel", ["space"], [GARDEN]),
        ("cancel", ["space", "w"], [GARDEN]),
    ],
    ids=[
        "space on save",
        "space then a letter on save",
        "a letter then space on save",
        "space then enter on save",
        "two spaces on save",
        "space on cancel",
        "space then a letter on cancel",
    ],
)
async def test_space_presses_save_and_cancel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    button: str,
    keys: list[str],
    saved: list[Machine],
) -> None:
    text = format_machines((GARDEN,))
    app, path = saved_app(tmp_path, text)
    saves = counted_saves(monkeypatch)
    async with app.run_test(size=(80, 24)) as pilot:
        form = await open_filled_form(app, pilot)
        inputs = field_inputs(form)
        form.query_one(f"#form-{button}").focus()
        await pilot.pause()
        # Sent together, as one console read hands them over.
        for key in keys:
            app.post_message(events.Key(key, CHARACTERS.get(key, key)))
        # Without the fix the form stays open; the assertions below show it.
        with suppress(TimeoutError):
            await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.pause()
        assert len(app.screen_stack) == 1
        assert app.is_running
        assert values(inputs) == FIELDS
    assert saves.call_count == (1 if button == "save" else 0)
    assert parse_machines(path.read_text(encoding="utf-8")) == saved
    if button == "cancel":
        assert path.read_text(encoding="utf-8") == text


async def test_space_on_save_arms_then_saves_with_the_rewrite_warning(
    tmp_path: Path,
) -> None:
    text = "# a note added elsewhere\n" + format_machines((GARDEN,))
    app, path = saved_app(tmp_path, text)
    async with app.run_test(size=(80, 24)) as pilot:
        form = await open_filled_form(app, pilot)
        inputs = field_inputs(form)
        save = form.query_one("#form-save")
        message = form.query_one("#form-message", Static)
        save.focus()
        await pilot.pause()
        await pilot.press("space")
        # Without the fix no warning comes; the assertions below show it.
        with suppress(TimeoutError):
            await wait_for(pilot, lambda: str(message.content) != "")
        assert str(message.content).startswith(WARNING)
        assert app.screen is form
        assert path.read_text(encoding="utf-8") == text
        # A press within the button's press effect is dropped, as for Enter.
        await wait_for(pilot, lambda: not save.has_class("-active"))
        await pilot.press("space")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        assert values(inputs) == FIELDS
    assert parse_machines(path.read_text(encoding="utf-8")) == [GARDEN, WEB]


@pytest.mark.parametrize(
    "keys",
    [["space", "enter"], ["space", "space"], ["enter", "space"]],
    ids=["space then enter", "two spaces", "enter then space"],
)
async def test_two_presses_together_on_save_save_an_edit_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keys: list[str]
) -> None:
    # An edit, not an add: a second save of an added machine stops at its ID,
    # which is in use by then, and would not be counted.
    text = format_machines((GARDEN,))
    app, path = saved_app(tmp_path, text)
    saves = counted_saves(monkeypatch)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("e")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        form = app.screen
        form.query_one("#form-name", Input).value = "Garden shed"
        form.query_one("#form-save").focus()
        await pilot.pause()
        # Sent together, as one console read hands them over.
        for key in keys:
            app.post_message(events.Key(key, CHARACTERS.get(key, key)))
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.pause()
        await pilot.pause()
        assert app.is_running
    assert saves.call_count == 1
    assert parse_machines(path.read_text(encoding="utf-8")) == [
        Machine("garden", "Garden shed", alias="garden-host")
    ]
