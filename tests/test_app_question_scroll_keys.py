"""Keys scroll a question's text when it overflows a small terminal.

Nothing in the delete or the Include question takes the focus, so Up, Down,
Page Up, Page Down, Home and End scroll the question's frame. The hint row
stays the frame's last row after every key and after a resize, and Y, N and
Escape answer as before. Fictional machines and paths in tmp_path only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual.widgets import Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, ConfirmInclude

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

STUDIO = Machine("studio", "Studio", user="dev", addresses=("192.0.2.40",))
# A 60-character name and a 130-character ID.
LONG = Machine(
    ("long-machine-id-" * 9)[:130],
    "Rack machine number one in the far corner of the server room",
    alias="rack-host",
)
COMMENTED_LONG = "# a note added elsewhere\n" + format_machines((LONG, STUDIO))
LONG_PATH = "/srv/" + "fictional-folder/" * 6 + "nested/config"


def hint_is_last(screen, frame) -> bool:
    return screen.query_one(".frame > .hint", Static).region.bottom == (
        frame.region.bottom - 1
    )


@pytest.mark.parametrize("answer", ["n", "escape", "y"])
@pytest.mark.parametrize("question", ["delete", "include"])
async def test_keys_scroll_a_long_question(
    tmp_path: Path, question: str, answer: str
) -> None:
    path = tmp_path / "machines.toml"
    path.write_text(COMMENTED_LONG, encoding="utf-8")
    app = SSHWorkbenchApp(
        parse_machines(COMMENTED_LONG), config_path=path, file_text=COMMENTED_LONG
    )
    answers: list[bool] = []
    async with app.run_test(size=(40, 16)) as pilot:
        if question == "delete":
            await pilot.press("x")
            kind, frame_id = ConfirmDelete, "#confirm-delete"
        else:
            app.push_screen(ConfirmInclude(Path(LONG_PATH), True), answers.append)
            kind, frame_id = ConfirmInclude, "#confirm-include"
        await wait_for(pilot, lambda: showing(app, kind))
        await pilot.pause()
        screen = app.screen
        frame = screen.query_one(frame_id)
        assert frame.max_scroll_y > 0
        assert frame.scroll_y == 0
        assert hint_is_last(screen, frame)
        for key, expected in (
            ("end", frame.max_scroll_y),
            ("home", 0),
            ("down", 1),
            ("up", 0),
            ("pagedown", frame.max_scroll_y),
            ("pageup", 0),
            ("end", frame.max_scroll_y),
        ):
            await pilot.press(key)
            await pilot.pause()
            assert frame.scroll_y == expected, key
            assert hint_is_last(screen, frame), key
        # Resized while scrolled to the end.
        await pilot.resize_terminal(40, 14)
        await wait_for(pilot, lambda: screen.size.height == 14)
        await pilot.pause()
        assert hint_is_last(screen, frame)
        assert frame.scroll_y <= frame.max_scroll_y
        await pilot.press(answer)
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.pause()
        assert app.is_running
    if question == "include":
        assert answers == [answer == "y"]
        assert path.read_text(encoding="utf-8") == COMMENTED_LONG
    elif answer == "y":
        assert parse_machines(path.read_text(encoding="utf-8")) == [STUDIO]
    else:
        assert path.read_text(encoding="utf-8") == COMMENTED_LONG


@pytest.mark.parametrize("question", ["delete", "include"])
async def test_up_and_down_step_one_row_after_the_terminal_grew_and_shrank(
    tmp_path: Path, question: str
) -> None:
    path = tmp_path / "machines.toml"
    path.write_text(COMMENTED_LONG, encoding="utf-8")
    app = SSHWorkbenchApp(
        parse_machines(COMMENTED_LONG), config_path=path, file_text=COMMENTED_LONG
    )
    async with app.run_test(size=(40, 16)) as pilot:
        if question == "delete":
            await pilot.press("x")
            kind, frame_id = ConfirmDelete, "#confirm-delete"
        else:
            app.push_screen(ConfirmInclude(Path(LONG_PATH), True))
            kind, frame_id = ConfirmInclude, "#confirm-include"
        await wait_for(pilot, lambda: showing(app, kind))
        await pilot.pause()
        screen = app.screen
        frame = screen.query_one(frame_id)
        assert frame.max_scroll_y >= 2
        await pilot.press("end")
        await pilot.pause()
        assert frame.scroll_y == frame.max_scroll_y
        # Grown until the whole text fits, then back to the small size.
        await pilot.resize_terminal(40, 60)
        await wait_for(pilot, lambda: screen.size.height == 60)
        await wait_for(pilot, lambda: frame.max_scroll_y == 0)
        await pilot.pause()
        assert frame.scroll_y == 0
        await pilot.resize_terminal(40, 16)
        await wait_for(pilot, lambda: screen.size.height == 16)
        await wait_for(pilot, lambda: frame.max_scroll_y >= 2)
        await pilot.pause()
        assert frame.scroll_y == 0
        for key, expected in (("down", 1), ("down", 2), ("up", 1), ("up", 0)):
            await pilot.press(key)
            await pilot.pause()
            assert frame.scroll_y == expected, key
            assert hint_is_last(screen, frame), key
        assert app.is_running
