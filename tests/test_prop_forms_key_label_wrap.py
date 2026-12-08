"""Property: a key label of any length, at any terminal size, wraps inside the
key picker's body, which never scrolls sideways (commit ea2c727). Fictional
machine, files in a temporary folder only."""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import OptionList

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import KeyChoice, KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", user="dev", addresses=("192.0.2.60",))
SSH = Path("~/.ssh")
# Printable text with spaces, punctuation a key name may hold, an accented
# letter and a wide character.
LABEL_CHARS = st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789 -_.:/()é日")


def labels(longest: int) -> st.SearchStrategy[str]:
    """A label up to `longest` characters: a short run of the characters
    repeated to a drawn length, so long labels are drawn as often as short."""
    return st.builds(
        lambda run, length: (run * length)[:length],
        st.text(LABEL_CHARS, min_size=1, max_size=12),
        st.integers(1, longest),
    )


# The first label is the highlighted one, checked drawn whole: short enough
# that its rows fit the list's cap of 8 at the narrowest size drawn here.
FIRST = labels(60)
OTHER = labels(150)
SIZES = st.tuples(st.integers(30, 120), st.integers(14, 30))


def started(folder: str) -> SSHWorkbenchApp:
    path = Path(folder) / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


def drawn(options: OptionList) -> str:
    """The list's visible rows as text, without spaces or the marker."""
    rows = (
        "".join(segment.text for segment in options.render_line(y))
        for y in range(options.size.height)
    )
    return "".join(rows).replace(" ", "").replace("▌", "")


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(
    first=FIRST,
    others=st.lists(OTHER, max_size=3),
    create=st.booleans(),
    size=SIZES,
)
async def test_any_key_label_wraps_inside_the_body(
    first: str, others: list[str], create: bool, size: tuple[int, int]
) -> None:
    labels = [first, *others]
    choices = [
        KeyChoice(SSH / f"id_{index}", label, create and index == len(labels) - 1)
        for index, label in enumerate(labels)
    ]
    with tempfile.TemporaryDirectory() as folder:
        app = started(folder)
        async with app.run_test(size=size) as pilot:
            app.push_screen(KeySetup(GARDEN, choices, None), [].append)
            await wait_for(pilot, lambda: showing(app, KeySetup))
            body = app.screen.query_one("#key-body")
            options = app.screen.query_one("#key-choices", OptionList)
            await wait_for(pilot, lambda: options.size.height > 0)
            await pilot.pause()
            # No cell of the list lies beside the body: nothing to scroll to.
            assert body.max_scroll_x == 0
            assert options.max_scroll_x == 0
            assert body.content_region.x <= options.region.x
            assert options.region.right <= body.content_region.right
            # The highlighted label is drawn whole, wrapped where it must be.
            assert first.replace(" ", "") in drawn(options)
