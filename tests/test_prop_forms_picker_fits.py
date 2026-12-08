"""Property: the key picker fits a terminal of 60x20 or more with its note, its
key list, its target systems and its hint row whole inside its frame, for any
number of keys, with or without a note.

3370c19 moved the note above the lists and made the lists borderless with a
capped height; before it, the note and the hint row fell outside the frame.
"""

import base64
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import Static

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

# An alias machine shows a note about the SSH config; a direct one shows none.
MACHINES = {
    "alias": Machine("garden", "Garden", alias="garden-host"),
    "direct": Machine("box", "Box", user="dev", addresses=("192.0.2.60",)),
}


def public_line(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), f"k{seed}").line


def no_command(arguments: list[str], name: str = "SSH") -> int:
    raise AssertionError("opening the picker runs no command")


def workspace(root: Path, mp: pytest.MonkeyPatch, machine: Machine, count: int):
    folder = root / "ssh"
    folder.mkdir()
    (folder / "config").write_text("", encoding="ascii")
    for index in range(count):
        line = public_line(index + 1)
        (folder / f"id_{index}.pub").write_text(line + "\n", "ascii")
    mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    mp.setattr(app_module, "run_native", no_command)
    mp.setattr(app_module, "find_ssh", lambda: "/fictional/ssh")
    mp.setattr(keys, "find_ssh_keygen", lambda: "/fictional/ssh-keygen")
    mp.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
    path = root / "machines.toml"
    text = format_machines((machine,))
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp((machine,), config_path=path, file_text=text)


def note_ready(screen: KeySetup, kind: str) -> bool:
    text = str(screen.query_one("#key-note", Static).content)
    return text.startswith("Your SSH config") if kind == "alias" else True


@settings(max_examples=2)
@given(
    width=st.integers(60, 160),
    height=st.integers(20, 50),
    kind=st.sampled_from(sorted(MACHINES)),
    count=st.integers(0, 12),
)
async def test_the_picker_shows_its_note_keys_and_hints_whole(
    width: int, height: int, kind: str, count: int
) -> None:
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        app = workspace(Path(temp), mp, MACHINES[kind], count)
        async with app.run_test(size=(width, height)) as pilot:
            await pilot.press("k")
            await wait_for(pilot, lambda: showing(app, KeySetup))
            screen = app.screen
            await wait_for(pilot, lambda: note_ready(screen, kind))
            await pilot.pause()
            box = screen.query_one("#key-setup")
            assert box.region.bottom <= height and box.region.right <= width
            # The hint row is the frame's last child.
            hints = box.children[-1]
            parts = ("#key-note", "#key-choices", "#key-system")
            for name, widget in [("hints", hints)] + [
                (part, screen.query_one(part)) for part in parts
            ]:
                region = widget.region
                assert region.height > 0, name
                assert box.region.contains_region(region), (name, region, box.region)
            # Whole inside the frame and not scrolled out of view either.
            for scroller in screen.query("#key-body"):
                assert scroller.max_scroll_y == 0
