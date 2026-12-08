"""Properties of the Windows install command's length limit; fictional keys only.

Windows sshd runs a command as `"c:\\windows\\system32\\cmd.exe" /c "<command>"`,
and cmd.exe takes a command line of at most 8191 characters. Every key line
either gives a command that fits, or is refused with one message; and every key
the documentation says fits does.
"""

import base64
import functools
import math
import struct

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.keys import (
    KEY_TYPES,
    KeySetupError,
    PublicKey,
    parse_public_key,
    windows_install_command,
)

CMD_BUDGET = 8191 - len('"c:\\windows\\system32\\cmd.exe" /c ""')
PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "
TOO_LARGE = (
    "This key is too large for the Windows install command, which cmd.exe "
    "limits to 8191 characters. Use an Ed25519 key or an RSA key of up to "
    "4096 bits; nothing was installed."
)


def key_blob(*parts: bytes) -> str:
    """Base64 of length-prefixed strings, as in an OpenSSH public key."""
    return base64.b64encode(
        b"".join(struct.pack(">I", len(part)) + part for part in parts)
    ).decode()


def rsa_key(bits: int, comment: str | None) -> PublicKey:
    """An RSA public key of the given size in the OpenSSH layout; no private half."""
    modulus = b"\x00" + b"\xc1" * (bits // 8)
    return PublicKey("ssh-rsa", key_blob(b"ssh-rsa", b"\x01\x00\x01", modulus), comment)


WORD = st.text("ABCXYZabcxyz0189._@+-", min_size=1, max_size=40)


def comments(max_size: int) -> st.SearchStrategy[str | None]:
    """No comment, or words of safe characters joined by single spaces."""
    words = st.lists(WORD, min_size=1, max_size=8).map(" ".join)
    return st.none() | words.map(lambda text: text[:max_size].strip())


@st.composite
def public_keys(draw: st.DrawFn, max_payload: int = 1400) -> PublicKey:
    """Any key line parse_public_key accepts, from tiny to far past the limit."""
    key_type = draw(st.sampled_from(sorted(KEY_TYPES)))
    size = draw(st.integers(min_value=0, max_value=max_payload))
    fill = draw(st.integers(min_value=0, max_value=255))
    key = PublicKey(
        key_type, key_blob(key_type.encode(), bytes([fill]) * size), draw(comments(100))
    )
    assert parse_public_key(key.line) == key
    return key


@functools.cache
def script_length_without_key() -> int:
    """Characters of the script around the key line, read from a small key."""
    small = PublicKey("ssh-ed25519", key_blob(b"ssh-ed25519", b"\x01" * 32))
    script = base64.b64decode(windows_install_command(small).removeprefix(PREFIX))
    return len(script.decode("utf-16-le")) - len(small.line)


def expected_length(key: PublicKey) -> int:
    """The command's length: the prefix, then base64 of the UTF-16 script."""
    chars = script_length_without_key() + len(key.line)
    return len(PREFIX) + 4 * math.ceil(2 * chars / 3)


@given(public_keys())
def test_windows_command_fits_cmd_or_is_refused_with_one_message(
    key: PublicKey,
) -> None:
    fits = expected_length(key) <= CMD_BUDGET
    try:
        command = windows_install_command(key)
    except KeySetupError as error:
        assert not fits, f"refused a key whose command fits: {expected_length(key)}"
        assert str(error) == TOO_LARGE
        return
    assert len(command) == expected_length(key)
    assert len(command) <= CMD_BUDGET, f"{len(command)} characters, over cmd.exe's"
    script = base64.b64decode(command.removeprefix(PREFIX)).decode("utf-16-le")
    assert f"$key = '{key.line}'\n" in script


# What docs/architecture.md promises fits: an RSA key of up to 5816 bits with a
# 100-character comment, up to 6416 bits with none; and the 6144-bit key with a
# 40-character comment that 0.2.0 fit. Every other key type is far smaller.
RSA_TIERS = ((5816, 100), (6144, 40), (6416, 0))


@st.composite
def promised_keys(draw: st.DrawFn) -> PublicKey:
    if draw(st.booleans()):
        top, longest = draw(st.sampled_from(RSA_TIERS))
        # Counted down from each tier's limit, so draws crowd the limit.
        bits = top - 8 * draw(st.integers(min_value=0, max_value=(top - 1024) // 8))
        size = longest - draw(st.integers(min_value=0, max_value=longest))
        comment = draw(st.text("ABCxyz019._@+-", min_size=size, max_size=size))
        return rsa_key(bits, comment or None)
    key_type = draw(st.sampled_from(sorted(KEY_TYPES - {"ssh-rsa"})))
    # nistp521's point is 133 bytes; sk keys add a short application string.
    size = draw(st.integers(min_value=0, max_value=200))
    blob = key_blob(key_type.encode(), b"\x04" * size, b"ssh:")
    return PublicKey(key_type, blob, draw(comments(100)))


@given(promised_keys())
def test_every_key_the_docs_promise_fits_gets_a_windows_command(
    key: PublicKey,
) -> None:
    assert parse_public_key(key.line) == key
    command = windows_install_command(key)
    assert len(command) <= CMD_BUDGET, f"{len(command)} characters, over cmd.exe's"
