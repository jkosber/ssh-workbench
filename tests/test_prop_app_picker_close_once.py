"""The link picker answers once, whatever keys one console read delivers.

Windows hands Textual one console read as back-to-back key events, so Enter or
Escape can be followed by more keys before the picker's screen is popped. The
first Enter or Escape decides: Enter opens the highlighted link once, Escape
opens nothing, the picker closes and the browser stays on screen, ready for
the next request. Fictional links only.
"""

from unittest.mock import Mock, call

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual import events
from textual.widgets import OptionList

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
CHARACTERS = {"enter": "\r", "escape": "\x1b"}
ANSWERS = st.sampled_from(["enter", "escape"])
# Moves are pressed one at a time. The answer arrives in one batch with the
# keys typed after it, a second Enter or Escape among them, before the picker
# can close.
AFTER = st.tuples(
    st.lists(st.sampled_from(["up", "down"]), max_size=1),
    ANSWERS,
    st.lists(st.sampled_from(["up", "down", "enter", "escape"]), max_size=1),
).map(lambda parts: [*parts[0], parts[1], *parts[2]])
ROUND = st.tuples(st.lists(st.sampled_from(["up", "down"]), max_size=2), ANSWERS, AFTER)


@settings(max_examples=3)
@given(rounds=st.lists(ROUND, min_size=1, max_size=2))
async def test_the_first_answer_in_a_batch_decides(
    rounds: list[tuple[list[str], str, list[str]]],
) -> None:
    opener = Mock(return_value=LinkResult.ACCEPTED)
    opened = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "open_link", opener)
        app = SSHWorkbenchApp((MACHINE,))
        async with app.run_test() as pilot:
            for moves, answer, after in rounds:
                await pilot.press("o")
                await wait_for(pilot, lambda: showing(app, LinkPicker))
                highlighted = 0
                for move in moves:
                    await pilot.press(move)
                    step = 1 if move == "down" else -1
                    highlighted = (highlighted + step) % len(MACHINE.links)
                assert app.screen.query_one(OptionList).highlighted == highlighted
                for key in [answer, *after]:
                    app.post_message(events.Key(key, CHARACTERS.get(key)))
                await pilot.pause()
                await wait_for(
                    pilot,
                    lambda: (
                        not app.is_running
                        or (len(app.screen_stack) == 1 and app._link_request is None)
                    ),
                )
                await pilot.pause()
                assert app.is_running
                assert len(app.screen_stack) == 1
                assert not isinstance(app.screen, LinkPicker)
                if answer == "enter":
                    opened.append(call(MACHINE.links[highlighted].url))
                assert opener.call_args_list == opened
