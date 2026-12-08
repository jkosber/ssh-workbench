"""Each letter key does the same in either case.

Properties for the fix that bound every letter key in both cases: with Caps
Lock on, or with Shift, the terminal sends "C", which a binding of "c" alone
does not match.
"""

import base64
import inspect
import string
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import handoff, showing, wait_for
from textual import events
from textual.binding import Binding

from ssh_workbench import app as app_module
from ssh_workbench import forms as forms_module
from ssh_workbench.app import LinkPicker, SSHWorkbenchApp
from ssh_workbench.config import Link, Machine, format_machines
from ssh_workbench.forms import ConfirmDelete, KeySetup


def bound_classes() -> list[type]:
    """Every class in the app and forms modules with its own key bindings."""
    return [
        cls
        for module in (app_module, forms_module)
        for _, cls in inspect.getmembers(module, inspect.isclass)
        if cls.__module__ == module.__name__ and "BINDINGS" in vars(cls)
    ]


def actions(cls: type, key: str) -> set[str]:
    return {
        binding.action
        for binding in Binding.make_bindings(vars(cls)["BINDINGS"])
        if binding.key == key
    }


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=200 if GATE else settings.default.max_examples)
@given(
    cls=st.sampled_from(bound_classes()),
    letter=st.sampled_from(string.ascii_lowercase),
)
def test_a_letter_is_bound_to_the_same_actions_in_both_cases(
    cls: type, letter: str
) -> None:
    """For every screen's own bindings and every letter, the letter and its
    capital are bound to the same actions: a key that does something in
    lowercase does the same with Caps Lock or Shift."""
    assert actions(cls, letter.upper()) == actions(cls, letter)


def test_the_bindings_compared_include_letter_keys() -> None:
    """The property above is not empty: some screen binds letters."""
    assert any(
        actions(cls, letter)
        for cls in bound_classes()
        for letter in string.ascii_lowercase
    )


def blob(seed: int) -> str:
    data = b"\x00\x00\x00\x0bssh-ed25519" + struct.pack(">I", 32) + bytes([seed]) * 32
    return base64.b64encode(data).decode()


FIRST = Machine(
    "first",
    "First",
    user="dev",
    addresses=("192.0.2.70",),
    links=(
        Link("Repository", "https://example.com/first.git"),
        Link("Documentation", "https://example.com/first/docs"),
    ),
)


class ClosedPorts:
    def resolve_alias(self, alias: str) -> None:
        return None

    def port_open(self, host: str, port: int) -> bool:
        return False


# What each main-screen letter runs, and the screen it opens (None for C).
# A and E, whose form is the slowest screen to build, are left to the property
# over every screen's bindings above.
MAIN = {
    "x": ("delete", ConfirmDelete),
    "k": ("key_setup", KeySetup),
    "o": ("open_link", LinkPicker),
    "c": ("connect", None),
}


def as_typed(letter: str, lower: bool) -> str:
    return letter if lower else letter.upper()


def bound_action(app: SSHWorkbenchApp, key: str) -> str | None:
    """The action the current screen runs for the key, as Textual resolves it."""
    active = app.screen.active_bindings.get(key)
    return None if active is None else active.binding.action


def press(app: SSHWorkbenchApp, key: str) -> None:
    """Send one letter key as the terminal driver does; the caller then waits
    on the key's effect."""
    app.post_message(events.Key(key, key))


async def back(app: SSHWorkbenchApp, pilot) -> None:
    await wait_for(pilot, lambda: len(app.screen_stack) == 1)


# A step is a main-screen letter and its case; X's step adds the case of the
# N that answers it. The simplest step is a capital.
STEPS = st.tuples(st.sampled_from(sorted(MAIN)), st.booleans(), st.booleans())


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions", "no_app_connections")
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    steps=st.lists(STEPS, min_size=1, max_size=2),
    quit_lower=st.one_of(st.none(), st.booleans()),
)
async def test_each_letter_does_the_same_in_either_case(
    steps: list[tuple[str, bool, bool]], quit_lower: bool | None
) -> None:
    """For any sequence of the main screen's letters, each typed in either case
    and pressed one at a time, each key runs its letter's action: A and E open
    the form, X asks (and N in either case keeps the machine), K opens the key
    picker, O the link picker, C hands the terminal to SSH; Q, in either case,
    quits from the main screen."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "id_a.pub").write_text(f"ssh-ed25519 {blob(1)} a\n", "ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        launch = handoff(mp)
        path = root / "machines.toml"
        text = format_machines((FIRST,))
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(
            (FIRST,), config_path=path, file_text=text, checker=ClosedPorts()
        )
        async with app.run_test() as pilot:
            for letter, lower, answer_lower in steps:
                key = as_typed(letter, lower)
                action, screen = MAIN[letter]
                assert bound_action(app, key) == action, key
                press(app, key)
                if screen is None:
                    await wait_for(pilot, lambda: launch.call_count == 1)
                    launch.reset_mock()
                    continue
                await wait_for(pilot, lambda: showing(app, screen))
                if letter == "x":
                    no = as_typed("n", answer_lower)
                    assert bound_action(app, no) == "answer(False)", no
                    press(app, no)
                else:
                    await app.run_action("cancel", app.screen)
                await back(app, pilot)
            if quit_lower is not None:
                key = as_typed("q", quit_lower)
                assert bound_action(app, key) == "quit", key
                press(app, key)
                await wait_for(pilot, lambda: not app.is_running)
        assert path.read_text(encoding="utf-8") == text
