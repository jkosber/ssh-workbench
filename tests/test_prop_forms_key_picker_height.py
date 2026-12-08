"""The key picker uses the whole terminal height before it scrolls.

For any choices, notes, "Not listed" line and terminal size, the picker stays
within the terminal, and it scrolls only once it fills every row: a picker
whose content fits shows it all. Fictional machine and keys; no file, SSH or
check is used.
"""

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.forms import KeyChoice, KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions"),
]

BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
WORDS = ("Add", "this", "line", "under", "Host", "IdentityFile", "~/.ssh/id_a")


def text(words: int) -> str | None:
    """A note or "Not listed" line of that many words; none for 0."""
    return " ".join(WORDS[index % len(WORDS)] for index in range(words)) or None


# A count, not a list of words, so a failure shrinks in few slow app runs.
TEXTS = st.integers(0, 40).map(text)
CHOICES = st.lists(
    st.builds(
        lambda name, note: KeyChoice(Path("~/.ssh") / name, f"{name}.pub", note=note),
        st.sampled_from(("id_a", "id_b", "id_ed25519_box", "my key")),
        TEXTS,
    ),
    min_size=1,
    max_size=5,
)


def note(screen: KeySetup) -> str:
    return str(screen.query_one("#key-note", Static).content)


def scrolls(screen: KeySetup) -> bool:
    """Whether the picker's frame or its body scrolls."""
    box = screen.query_one("#key-setup")
    return any(part.max_scroll_y > 0 for part in (box, *box.query("#key-body")))


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=4 if GATE else settings.default.max_examples)
@given(
    choices=CHOICES,
    unlisted=TEXTS,
    width=st.integers(40, 110),
    height=st.integers(10, 30),
)
async def test_the_picker_scrolls_only_once_it_fills_the_height(
    choices: list[KeyChoice],
    unlisted: str | None,
    width: int,
    height: int,
) -> None:
    app = SSHWorkbenchApp((BOX,))
    async with app.run_test(size=(width, height)) as pilot:
        app.push_screen(KeySetup(BOX, choices, None, unlisted))
        await wait_for(pilot, lambda: showing(app, KeySetup))
        screen = app.screen
        # The first choice is highlighted; its note, if any, shows.
        await wait_for(pilot, lambda: note(screen) == (choices[0].note or ""))
        await pilot.pause()
        box = screen.query_one("#key-setup")
        assert box.region.height <= height
        if scrolls(screen):
            assert box.region.height == height
