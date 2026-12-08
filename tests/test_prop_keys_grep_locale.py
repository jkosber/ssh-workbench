"""Duplicate detection in the POSIX install command, for any authorized_keys bytes.

sshd reads authorized_keys as bytes: a comment or an options field may hold
bytes that are not UTF-8. The install command finds an active copy of the key
on any such line, in any locale, and skips commented-out copies. Each example
runs the real command with sh against its own temporary home.
"""

import base64
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.keys import PublicKey, posix_install_command

INSTALLED = "SSH Workbench: key installed.\n"
ALREADY = "SSH Workbench: the key was already installed.\n"
# The command's comment test, "^[[:space:]]*#", in the C locale's classes.
COMMENT_LINE = re.compile(rb"[ \t\v\f\r]*#")
# Any byte but the line feed; NUL makes grep read the file as binary.
LINE_BYTES = st.binary(max_size=24).map(
    lambda data: data.replace(b"\n", b"").replace(b"\0", b"")
)
SPACE = st.sampled_from([b"", b" ", b"  ", b"\t", b" \t"])
LOCALES = st.sampled_from(
    [{"LC_ALL": "C.UTF-8"}, {"LC_ALL": "C"}, {"LANG": "C.UTF-8", "LC_ALL": ""}]
)


def ed25519_key(seed: bytes) -> PublicKey:
    data = b"".join(
        struct.pack(">I", len(part)) + part for part in (b"ssh-ed25519", seed)
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), "dev@workstation")


@st.composite
def key_files(draw: st.DrawFn, key: PublicKey) -> bytes:
    """authorized_keys bytes: active and commented copies of the key among others."""
    blob = key.blob.encode()
    lines: list[bytes] = []
    for kind in draw(
        st.lists(st.sampled_from(["active", "commented", "other"]), max_size=5)
    ):
        if kind == "other":
            line = draw(LINE_BYTES)
        else:
            options = draw(st.sampled_from([b"", b'from="192.0.2.0/24" ']))
            line = options + b"ssh-ed25519 " + blob + b" " + draw(LINE_BYTES)
            if kind == "commented":
                line = b"#" + draw(SPACE) + line
            line = draw(SPACE) + line
        lines.append(line)
    ending = draw(st.sampled_from([b"\n", b"\r\n"]))
    text = b"".join(line + ending for line in lines)
    if text and draw(st.booleans()):
        text = text.removesuffix(ending)
    return text


def has_active_copy(text: bytes, blob: str) -> bool:
    return any(
        blob.encode() in line and not COMMENT_LINE.match(line)
        for line in text.split(b"\n")
    )


def install(home: Path, key: PublicKey, env: dict[str, str]) -> str:
    sh = shutil.which("sh")
    assert sh is not None, "A POSIX sh is needed to run the install command"
    result = subprocess.run(
        [sh, "-c", posix_install_command(key)],
        env={**os.environ, "HOME": home.as_posix(), **env},
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.decode("ascii")


@settings(max_examples=30)
@given(
    st.binary(min_size=32, max_size=32).flatmap(
        lambda seed: st.tuples(st.just(ed25519_key(seed)), key_files(ed25519_key(seed)))
    ),
    LOCALES,
)
def test_posix_install_finds_an_active_copy_whatever_its_bytes(
    drawn: tuple[PublicKey, bytes], env: dict[str, str]
) -> None:
    key, existing = drawn
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        keys_file = home / ".ssh" / "authorized_keys"
        keys_file.parent.mkdir()
        keys_file.write_bytes(existing)

        said = install(home, key, env)

        if has_active_copy(existing, key.blob):
            assert said == ALREADY
            assert keys_file.read_bytes() == existing
        else:
            assert said == INSTALLED
            gap = b"\n" if existing and not existing.endswith(b"\n") else b""
            assert keys_file.read_bytes() == existing + gap + f"{key.line}\n".encode()
