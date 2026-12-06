"""Properties: only an active copy of the key counts as installed (3702c9a).

sshd skips a line whose first character after spaces and tabs is #. For any
fictional key and any authorized_keys file built from active copies, commented
copies, other keys, other comments and blank lines, with LF or CRLF endings,
both install scripts report the key as installed exactly when an active line
holds it; otherwise they append it once and keep every existing byte.
The scripts run only against temporary folders.
"""

import base64
import os
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.keys import (
    KEY_TYPES,
    PublicKey,
    posix_install_command,
    windows_install_command,
)

INSTALLED = "SSH Workbench: key installed.\n"
ALREADY = "SSH Workbench: the key was already installed.\n"
SAFE = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._@+-"
# Printable ASCII; # and quotes included, line breaks excluded.
TEXT = st.text(st.characters(min_codepoint=32, max_codepoint=126), max_size=20)
BLANKS = st.text(st.sampled_from(" \t"), max_size=3)
OPTIONS = st.sampled_from(
    ["", 'from="192.0.2.0/24" ', 'command="echo #" ', "no-pty ", 'command="#" ']
)


def make_blob(key_type: str, payload: bytes) -> str:
    """Base64 in the OpenSSH layout: a length-prefixed type, then key data."""
    data = (
        struct.pack(">I", len(key_type))
        + key_type.encode()
        + struct.pack(">I", len(payload))
        + payload
    )
    return base64.b64encode(data).decode()


@st.composite
def public_keys(draw: st.DrawFn) -> PublicKey:
    key_type = draw(st.sampled_from(sorted(KEY_TYPES)))
    payload = draw(st.binary(min_size=1, max_size=48))
    comment = draw(st.none() | st.text(st.sampled_from(SAFE), min_size=1, max_size=12))
    return PublicKey(key_type, make_blob(key_type, payload), comment)


@dataclass(frozen=True)
class Line:
    text: str
    active_copy: bool


KINDS = ("commented", "active", "other-key", "other-comment", "blank")


@st.composite
def lines_for(draw: st.DrawFn, key: PublicKey, kinds: tuple[str, ...] = KINDS) -> Line:
    kind = draw(st.sampled_from(kinds))
    lead = draw(BLANKS)
    copy = draw(st.sampled_from([key.line, f"{key.type} {key.blob}", key.blob]))
    if kind == "commented":
        hashes = draw(st.text(st.sampled_from("# \t"), max_size=3))
        return Line(f"{lead}#{hashes}{draw(OPTIONS)}{copy}{draw(TEXT)}", False)
    if kind == "active":
        tail = draw(st.sampled_from(["", " old", " # not a comment"]))
        body = f"{key.type} {key.blob}{tail}"
        return Line(f"{lead}{draw(OPTIONS)}{body}", True)
    if kind == "other-key":
        other = make_blob(key.type, draw(st.binary(min_size=1, max_size=48)))
        text = f"{lead}{draw(OPTIONS)}{key.type} {other} other"
        return Line(text, False) if key.blob not in text else Line("", False)
    if kind == "other-comment":
        text = f"{lead}#{draw(TEXT)}"
        return Line(text, False) if key.blob not in text else Line("#", False)
    return Line(lead, False)


@st.composite
def key_files(
    draw: st.DrawFn, commented_copy: bool = False
) -> tuple[PublicKey, bytes | None, bool]:
    """A key, the existing file (None when absent) and whether it is installed.

    With `commented_copy`, the file holds at least one commented-out copy.
    """
    key = draw(public_keys())
    lines = draw(st.lists(lines_for(key), max_size=6))
    if commented_copy:
        at = draw(st.integers(min_value=0, max_value=len(lines)))
        lines.insert(at, draw(lines_for(key, ("commented",))))
    if not lines and draw(st.booleans()):
        return key, None, False
    text = ""
    for index, line in enumerate(lines):
        last = index == len(lines) - 1
        ending = draw(st.sampled_from(["\n", "\r\n", ""] if last else ["\n", "\r\n"]))
        text += line.text + ending
    return key, text.encode(), any(line.active_copy for line in lines)


def expected_file(old: bytes | None, key: PublicKey, newline: bytes) -> bytes:
    old = old or b""
    if old and not old.endswith(b"\n"):
        old += newline
    return old + key.line.encode() + newline


def posix_shell() -> str:
    found = shutil.which("sh")
    if found is None and os.name == "nt":
        git_shell = Path(os.environ.get("ProgramFiles", "C:\\Program Files"))
        git_shell = git_shell / "Git" / "bin" / "sh.exe"
        found = str(git_shell) if git_shell.is_file() else None
    assert found is not None, "A POSIX sh is needed to run the install command"
    return found


@settings(max_examples=40)
@given(key_files())
def test_posix_install_counts_only_an_active_copy(
    case: tuple[PublicKey, bytes | None, bool],
) -> None:
    key, old, installed = case
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        keys_file = home / ".ssh" / "authorized_keys"
        if old is not None:
            keys_file.parent.mkdir()
            keys_file.write_bytes(old)

        result = subprocess.run(
            [posix_shell(), "-c", posix_install_command(key)],
            env={**os.environ, "HOME": home.as_posix()},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        assert (result.returncode, result.stderr) == (0, "")
        if installed:
            assert result.stdout == ALREADY
            assert keys_file.read_bytes() == old
        else:
            assert result.stdout == INSTALLED
            assert keys_file.read_bytes() == expected_file(old, key, b"\n")


WINDOWS_PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "


def run_windows_script(home: Path, key: PublicKey) -> subprocess.CompletedProcess[str]:
    """The standard-user branch with USERPROFILE in `home`, output captured.

    The administrator detection uses Windows-only APIs, so it is replaced by
    `$admin = $false`; nothing else in the script changes.
    """
    command = windows_install_command(key)
    assert command.startswith(WINDOWS_PREFIX)
    script = base64.b64decode(command.removeprefix(WINDOWS_PREFIX)).decode("utf-16-le")
    lines = script.splitlines(keepends=True)
    detect = [line for line in lines if line.startswith(("$me = ", "$admin = "))]
    assert len(detect) == 2
    for line in detect:
        script = script.replace(line, "")
    script = "$admin = $false\n" + script
    # Windows targets run Windows PowerShell 5.1; elsewhere pwsh runs the script.
    shell = shutil.which("powershell") or shutil.which("pwsh")
    assert shell is not None, "PowerShell is needed to run the Windows script"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={**os.environ, "USERPROFILE": str(home), "ProgramData": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


# Each example starts PowerShell, about half a second, so every file drawn here
# holds a commented-out copy.
@settings(max_examples=3)
@given(key_files(commented_copy=True))
def test_windows_install_counts_only_an_active_copy(
    case: tuple[PublicKey, bytes | None, bool],
) -> None:
    key, old, installed = case
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        keys_file = home / ".ssh" / "authorized_keys"
        if old is not None:
            keys_file.parent.mkdir()
            keys_file.write_bytes(old)

        result = run_windows_script(home, key)

        assert (result.returncode, result.stderr) == (0, ""), result.stdout
        if installed:
            assert result.stdout == ALREADY
            assert keys_file.read_bytes() == old
        else:
            assert result.stdout == INSTALLED
            assert keys_file.read_bytes() == expected_file(old, key, b"\r\n")
