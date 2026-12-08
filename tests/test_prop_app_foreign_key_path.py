"""K for a direct machine key, in either system's path form.

A machine file shared between Windows and Linux may hold either system's
absolute key path, and the loader accepts both. On this system the other
system's form is not absolute: Linux reads `C:\\Users\\example\\id` or a UNC path
as a file in the working folder, and Windows reads `/home/example/id` against
the working folder's drive. For every key the loader accepts, K offers the
machine's key only when it is absolute here or under `~`; any other key ends K
with the same message, before anything is handed off, even when a key pair
sits at the path it would name in the working folder. Everything is fictional
and substituted: no real ssh, key, SSH folder or machine file.
"""

import base64
import struct
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, is_valid_key_path
from ssh_workbench.forms import KeyChoice, KeySetup
from ssh_workbench.keys import KeySetupError, PublicKey
from ssh_workbench.ssh import key_argument

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
MESSAGE = "This machine's key is a path for another system; nothing was installed."
WINDOWS = sys.platform == "win32"


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


PLANTED = PublicKey("ssh-ed25519", blob(0x5A), "planted")

# One path part: no separator, no drive colon; "." and ".." name no file.
PART = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._- ",
    min_size=1,
    max_size=8,
).filter(lambda part: part not in (".", "..") and part == part.strip())
PARTS = st.lists(PART, min_size=1, max_size=4)
SEPARATOR = st.sampled_from(["\\", "/"])


@st.composite
def joined(draw: st.DrawFn, parts: list[str]) -> str:
    """The parts joined by a separator drawn for each gap, either system's."""
    text = parts[0]
    for part in parts[1:]:
        text += draw(SEPARATOR) + part
    return text


@st.composite
def foreign_keys(draw: st.DrawFn) -> str:
    """A key path absolute only on the other system."""
    parts = draw(PARTS)
    if WINDOWS:
        return "/" + "/".join(parts)
    if draw(st.booleans()):
        drive = draw(st.sampled_from("ACDZcz"))
        return f"{drive}:{draw(SEPARATOR)}{draw(joined(parts))}"
    server, share = draw(PART), draw(PART)
    return f"\\\\{server}\\{share}\\{draw(joined(parts))}"


@st.composite
def native_keys(draw: st.DrawFn) -> tuple[str, list[str]]:
    """A key under `~` (its form) or absolute here (its parts, placed under a
    temporary folder by the test)."""
    parts = draw(PARTS)
    if draw(st.booleans()):
        return "~" + draw(SEPARATOR) + draw(joined(parts)), parts
    return "", parts


@contextmanager
def workspace() -> Iterator[tuple[Path, Path]]:
    """A temporary working folder, home folder and empty SSH folder for one
    example; returns the working folder and the home folder."""
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as mp:
        root = Path(name)
        work, home, folder = root / "work", root / "home", root / "ssh"
        for path in (work, home, folder):
            path.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        mp.chdir(work)
        mp.setattr(Path, "home", classmethod(lambda cls: home))
        yield work, home


def plant(private: Path) -> None:
    """A fictional key pair at `private`, its folders made first."""
    private.parent.mkdir(parents=True, exist_ok=True)
    Path(f"{private}.pub").write_text(PLANTED.line + "\n", "ascii")
    private.write_text("fictional private half\n", "ascii")


def choices_for(key: str) -> list[KeyChoice]:
    machine = Machine("keyed", "Keyed", addresses=("192.0.2.61",), key=key)
    app = SSHWorkbenchApp((machine,))
    return app._key_choices(machine, None, Path.cwd())


@st.composite
def key_forms(draw: st.DrawFn) -> tuple[str, list[str]]:
    """Either system's key form; an empty form with parts stands for a key
    absolute here, which the test places under a temporary folder."""
    if draw(st.booleans()):
        return draw(foreign_keys()), []
    return draw(native_keys())


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=50 if GATE else settings.default.max_examples)
@given(key_forms())
async def test_a_machine_key_is_offered_only_when_absolute_here_or_under_home(
    drawn: tuple[str, list[str]],
) -> None:
    form, parts = drawn
    with workspace() as (work, _):
        key = form or str(work.parent.joinpath("keys", *parts))
        assume(is_valid_key_path(key))
        here = key.startswith(("~/", "~\\")) or Path(key).is_absolute()
        if here:
            plant(Path(key_argument(key)))
        elif not WINDOWS:
            # Linux reads the other form as a path under the working folder:
            # a pair planted there must still not be offered.
            plant(work / key)
        try:
            offered: list[KeyChoice] | str = choices_for(key)
        except KeySetupError as error:
            offered = str(error)
        expected = (
            [KeyChoice(Path(key_argument(key)), f"{key} (this machine's key)")]
            if here
            else MESSAGE
        )
        assert offered == expected


class Native:
    """Records each handed-off command; every step exits 0."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        return 0


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


# One key of each form the other system writes: the app runs once per
# example, so the forms are listed rather than drawn part by part.
FOREIGN_FORMS = (
    ["/home/example/.ssh/id_ed25519", "/k", "/home/example/keys/id x"]
    if WINDOWS
    else [
        "C:\\Users\\example\\.ssh\\id_ed25519",
        "C:/Users/example/.ssh/id_ed25519",
        "z:\\Users/example\\id-x",
        "\\\\server\\share\\id_ed25519",
        "\\\\server\\share\\keys/id x",
    ]
)


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(st.sampled_from(FOREIGN_FORMS))
async def test_k_on_a_key_for_the_other_system_hands_nothing_off(key: str) -> None:
    assert is_valid_key_path(key)
    native = Native()
    suspended: list[bool] = []
    machine = Machine("winkey", "Winkey", addresses=("192.0.2.70",), key=key)
    with workspace() as (work, _), pytest.MonkeyPatch.context() as mp:
        if not WINDOWS:
            plant(work / key)
        path = work.parent / "machines.toml"
        text = format_machines((machine,))
        path.write_text(text, encoding="utf-8")
        mp.setattr(app_module, "run_native", native)
        mp.setattr(app_module, "find_ssh", lambda: SSH)
        mp.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        mp.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        mp.setattr(
            HeadlessDriver,
            "suspend_application_mode",
            lambda self: suspended.append(True),
        )
        mp.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
        app = SSHWorkbenchApp((machine,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            await pilot.press("k")
            await wait_for(
                pilot,
                lambda: (
                    isinstance(app.screen, KeySetup)
                    or "Machine 1:" in connection_status(app)
                ),
            )
            assert not isinstance(app.screen, KeySetup)
            assert connection_status(app) == f"{MESSAGE} Machine 1: winkey"
            assert app.is_running
        assert path.read_text(encoding="utf-8") == text
    assert native.calls == []
    assert suspended == []
