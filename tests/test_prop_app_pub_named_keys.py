"""Property: a key file the SSH config names by its .pub is never reported as a
key without a .pub; every private key without a valid .pub still is."""

import base64
import struct
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.app import _unlisted_keys
from ssh_workbench.status import AliasTarget


def key_line(seed: int) -> str:
    data = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32)
    data += bytes([seed]) * 32
    return f"ssh-ed25519 {base64.b64encode(data).decode()} fictional-{seed}"


# A file is a private half (never opened), a valid public key or a broken one.
KINDS = ("private", "valid", "broken")
STEMS = st.text(alphabet="ab_-.", min_size=1, max_size=4).filter(
    # Windows drops trailing dots; dots alone name no key.
    lambda stem: stem.strip(".") and not stem.endswith(".")
)
NAMES = st.builds(lambda stem, tail: stem + tail, STEMS, st.sampled_from(("", ".pub")))


@st.composite
def layouts(draw) -> tuple[dict[str, str], list[tuple[str, bool]]]:
    files = draw(st.dictionaries(NAMES, st.sampled_from(KINDS), max_size=6))
    named = st.one_of(st.sampled_from(sorted(files)), NAMES) if files else NAMES
    values = draw(st.lists(st.tuples(named, st.booleans()), max_size=6))
    return files, values


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=50 if GATE else settings.default.max_examples)
@given(layouts())
def test_only_private_keys_without_a_valid_pub_are_unlisted(layout) -> None:
    files, values = layout
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "ssh"
        folder.mkdir()
        for name, kind in files.items():
            text = key_line(len(name)) if kind == "valid" else "not a key"
            if kind == "private":
                text = "fictional private half"
            (folder / name).write_text(text + "\n", encoding="ascii")
        identity_files = tuple(
            f"~/ssh/{name}" if tilde else str(folder / name) for name, tilde in values
        )
        target = AliasTarget(
            "192.0.2.10", 22, proxied=False, identity_files=identity_files
        )
        unlisted = _unlisted_keys(target, folder)

    def has_valid_pub(name: str) -> bool:
        return files.get(f"{name}.pub") == "valid"

    assert len(unlisted) == len(set(unlisted))
    for name in unlisted:
        # A .pub file is a public key, not a private key that lacks one.
        assert not name.endswith(".pub"), (name, unlisted)
        assert name in files and not has_valid_pub(name), (name, unlisted)
    for name, _ in values:
        if name in files and not name.endswith(".pub") and not has_valid_pub(name):
            assert name in unlisted, (name, unlisted)
