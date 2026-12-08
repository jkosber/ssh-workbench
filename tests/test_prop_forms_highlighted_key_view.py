"""Property: in the key picker the highlighted key stays in view on a small
terminal, whatever note shows above the list as the highlight moves (commit
c2bd906). Fictional machine and key names only."""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import OptionList, Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.display import display_text
from ssh_workbench.forms import KeyChoice, KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", user="dev", addresses=("192.0.2.60",))
SSH = Path("~/.ssh")
CHARS = st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789 -_.:/~")


def texts(longest: int) -> st.SearchStrategy[str]:
    """Text up to `longest` characters: a short run repeated to a drawn
    length, so long text is drawn as often as short."""
    return st.builds(
        lambda run, length: (run * length)[:length],
        st.text(CHARS, min_size=1, max_size=12),
        st.integers(1, longest),
    )


# A long note is drawn first for every key but the first, which is drawn
# without one first: the example Hypothesis shrinks toward is the order the
# fix is about, a note that grows above the list as the highlight moves down.
LONG_FIRST = st.integers(0, 299).map(lambda less: 300 - less)
NOTE = st.builds(
    lambda run, length: (run * length)[:length],
    st.text(CHARS, min_size=1, max_size=12),
    LONG_FIRST,
)
CHOICES = st.tuples(
    st.tuples(texts(80), st.one_of(st.none(), NOTE)),
    st.lists(st.tuples(texts(80), st.one_of(NOTE, st.none())), min_size=1, max_size=5),
).map(lambda split: [split[0], *split[1]])
KEYS = st.sampled_from(["down", "up", "home", "end", "pagedown", "pageup"])
SMALL_FIRST = st.tuples(
    st.integers(0, 50).map(lambda extra: 30 + extra),
    st.integers(0, 12).map(lambda extra: 12 + extra),
)


def started(folder: str) -> SSHWorkbenchApp:
    path = Path(folder) / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


def marker_rows(options: OptionList) -> list[int]:
    """The screen rows where the list draws the selection marker."""
    return [
        options.region.y + y
        for y in range(options.size.height)
        if "".join(s.text for s in options.render_line(y)).startswith("▌")
    ]


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    choices=CHOICES,
    warning=st.one_of(st.none(), texts(200)),
    unlisted=st.one_of(st.none(), texts(150)),
    size=SMALL_FIRST,
    keys=st.lists(KEYS, min_size=1, max_size=6),
)
async def test_the_highlighted_key_stays_in_view(
    choices: list[tuple[str, str | None]],
    warning: str | None,
    unlisted: str | None,
    size: tuple[int, int],
    keys: list[str],
) -> None:
    offered = [
        KeyChoice(SSH / f"id_{index}", label, index == len(choices) - 1, note)
        for index, (label, note) in enumerate(choices)
    ]
    with tempfile.TemporaryDirectory() as folder:
        app = started(folder)
        async with app.run_test(size=size) as pilot:
            app.push_screen(KeySetup(GARDEN, offered, warning, unlisted), [].append)
            await wait_for(pilot, lambda: showing(app, KeySetup))
            screen = app.screen
            body = screen.query_one("#key-body")
            options = screen.query_one("#key-choices", OptionList)
            note = screen.query_one("#key-note", Static)

            def shown() -> bool:
                """The highlighted choice's note and marker are drawn."""
                index = options.highlighted
                if index is None:
                    return False
                text = offered[index].note or warning or ""
                prompt = options.get_option_at_index(index).prompt
                return str(note.content) == display_text(text) and str(
                    prompt
                ).startswith("▌")

            await wait_for(pilot, shown)
            for key in keys:
                await pilot.press(key)
                await wait_for(pilot, shown)
                # The layout the note changes, then the scroll queued after it.
                for _ in range(4):
                    await pilot.pause()
                (row,) = marker_rows(options)
                assert body.region.y <= row < body.region.bottom, (key, row)
