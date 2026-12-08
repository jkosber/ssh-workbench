"""A machine-list highlight that arrives late changes nothing.

A highlight reaches the app one parent at a time, so it can arrive after the
list that sent it is gone. One from a list the app has since replaced (a save
rebuilds the panes) leaves the details and the position as they are, even when
its row is past the end of the new list. One that arrives once the app has
stopped and its screens are gone is ignored too, and the app ends without an
error. Fictional machines in a temporary folder only.
"""

import asyncio
import tempfile
from pathlib import Path

import pytest
from support import showing, wait_for
from textual.app import ScreenStackError
from textual.widgets import ListView, Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


def started(ids: list[str], folder: str) -> SSHWorkbenchApp:
    machines = [Machine(i, i.title(), alias=f"{i}-host") for i in ids]
    text = format_machines(machines)
    path = Path(folder) / "machines.toml"
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


def shown(app: SSHWorkbenchApp) -> tuple[str, str]:
    """The details' machine name and the list label's position."""
    name = app.query_one("#details-name", Static).content
    position = app.query_one("#list-position", Static).content
    return str(name), str(position)


@pytest.mark.parametrize(
    ("ids", "moves", "expected"),
    [
        # The old list's row 1 is past the end of the one-machine list.
        (["garden", "studio"], [], ("Garden", "1/1")),
        # The old list's row 1 is Lab in the new list; Garden is selected.
        (["garden", "studio", "lab"], ["up"], ("Garden", "1/2")),
    ],
)
async def test_a_highlight_from_a_replaced_list_changes_nothing(
    ids: list[str], moves: list[str], expected: tuple[str, str]
) -> None:
    with tempfile.TemporaryDirectory() as folder:
        app = started(ids, folder)
        async with app.run_test() as pilot:
            old = app.query_one(ListView)
            old.index = 1
            await wait_for(pilot, lambda: shown(app)[0] == ids[1].title())
            row = old.highlighted_child
            await wait_for(pilot, lambda: app.check_action("delete", ()) is True)
            await pilot.press("x")
            await wait_for(pilot, lambda: showing(app, ConfirmDelete))
            await pilot.press("y")
            await wait_for(
                pilot,
                lambda: (
                    not app._rebuilding
                    and app._machine_list() not in (None, old)
                    and app._machine_list().index is not None
                ),
            )
            for move in moves:
                await pilot.press(move)
            await wait_for(pilot, lambda: shown(app) == expected)
            handled: list[bool] = []
            app.post_message(ListView.Highlighted(old, row))
            app.call_later(handled.append, True)
            await wait_for(pilot, lambda: handled or not app.is_running)
            assert app.is_running
            assert shown(app) == expected


async def test_a_highlight_after_the_screens_are_gone_is_ignored() -> None:
    with tempfile.TemporaryDirectory() as folder:
        app = started(["garden", "studio"], folder)

        async def until_the_screens_are_gone() -> None:
            # Holds the app's messages, the highlight among them, until its
            # shutdown has removed every screen.
            async with asyncio.timeout(5):
                while app.screen_stack:
                    await asyncio.sleep(0)

        try:
            async with app.run_test() as pilot:
                machine_list = app.query_one(ListView)
                await wait_for(pilot, lambda: shown(app) == ("Garden", "1/2"))
                app.call_later(until_the_screens_are_gone)
                app.post_message(
                    ListView.Highlighted(machine_list, machine_list.highlighted_child)
                )
                app.exit()
        except ScreenStackError as error:
            pytest.fail(f"a highlight after the screens were gone raised: {error}")
        assert app.return_code == 0
