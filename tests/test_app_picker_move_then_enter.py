"""Keys in the link picker act in the order they arrive.

One console read can hand Textual several keys back to back. A move such as
Up or Down that arrives before Enter has moved the highlight by the time Enter
is handled, so Enter opens the link those moves reached, not the one
highlighted before them. Fictional links only.
"""

from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual import events

from ssh_workbench import app as app_module
from ssh_workbench.app import LinkPicker, SSHWorkbenchApp
from ssh_workbench.config import Link, Machine
from ssh_workbench.links import LinkResult

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

MACHINE = Machine(
    "picker-box",
    "Picker box",
    alias="picker-host",
    links=(
        Link("One", "https://example.invalid/one"),
        Link("Two", "https://example.invalid/two"),
        Link("Three", "https://example.invalid/three"),
    ),
)


@settings(max_examples=3)
# One or two steps the same way: never back where the highlight started.
@given(
    moves=st.tuples(st.sampled_from(["up", "down"]), st.integers(1, 2)).map(
        lambda move: [move[0]] * move[1]
    )
)
async def test_enter_opens_the_link_the_moves_before_it_reached(
    moves: list[str],
) -> None:
    highlighted = 0
    for move in moves:
        step = 1 if move == "down" else -1
        highlighted = (highlighted + step) % len(MACHINE.links)
    opener = Mock(return_value=LinkResult.ACCEPTED)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "open_link", opener)
        app = SSHWorkbenchApp((MACHINE,))
        async with app.run_test() as pilot:
            await pilot.press("o")
            await wait_for(pilot, lambda: showing(app, LinkPicker))
            for key in [*moves, "enter"]:
                app.post_message(events.Key(key, "\r" if key == "enter" else None))
            await pilot.pause()
            await wait_for(
                pilot,
                lambda: len(app.screen_stack) == 1 and app._link_request is None,
            )
            opener.assert_called_once_with(MACHINE.links[highlighted].url)
