"""Property: the empty and no-file screens never run off the side of the screen.

Before 2d3ffc6 the no-file message sat in a box as wide as its longest line, up
to 76 columns, so on a terminal narrower than that box a long path and the
format sentence ran off the right edge, where nothing can scroll to them.
"""

import re
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.widgets import Static

from ssh_workbench.app import SSHWorkbenchApp

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions"),
]

# Box-drawing characters (a border, if the message has one) and white space
# are not part of the message's text; wrapping may drop a space at a break.
FRAME_OR_SPACE = re.compile(r"[\s\u2500-\u257f]")

PATH_PART = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789-_. éß目"),
    min_size=1,
    max_size=40,
).filter(lambda part: part.strip(" .") != "")


def visible(text: str) -> str:
    return FRAME_OR_SPACE.sub("", text)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=6 if GATE else settings.default.max_examples)
@given(
    width=st.integers(20, 160),
    height=st.integers(10, 50),
    parts=st.none() | st.lists(PATH_PART, min_size=1, max_size=6),
    supplied=st.booleans(),
)
async def test_the_empty_screen_wraps_inside_any_terminal_width(
    width: int, height: int, parts: list[str] | None, supplied: bool
) -> None:
    path = None if parts is None else Path("fictional", *parts, "machines.toml")
    # An empty machine file was given, or none was found or chosen.
    machines = [] if supplied else None
    app = SSHWorkbenchApp(machines, config_path=path)
    async with app.run_test(size=(width, height)) as pilot:
        await pilot.pause()
        screen = app.screen.region
        box = app.query_one("#empty-state")
        assert screen.x <= box.region.x and box.region.right <= screen.right
        lines = list(box.query(Static)) or [box]
        for line in lines:
            region = line.region
            assert screen.x <= region.x and region.right <= screen.right
            rendered = "".join(line.render_line(y).text for y in range(region.height))
            # Every character of the message is drawn: none is cut at the edge.
            assert visible(rendered) == visible(str(line.content))
