"""A `.pub` file named only by dots names no key (fix e50c8f7).

`ssh-keygen -y -f key > ~/.ssh/$UNSET.pub` leaves a file named `.pub`. For
any mix of `.pub` names, including an empty or dot-only part before `.pub`,
K lists exactly the files that hold a valid key and name a private key, and
never crashes. Everything is fictional: a fresh temporary folder per example.
"""

import base64
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.keys import PublicKey, public_key_files

BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
# The part before .pub: empty, only dots, or a name; lowercase, so names stay
# distinct where file names ignore case.
STEMS = st.text(alphabet="ab.", max_size=4)
CONTENTS = ("valid", "invalid", "folder")
FOLDERS = st.dictionaries(STEMS, st.sampled_from(CONTENTS), max_size=6)


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


def key_line(seed: int) -> str:
    return PublicKey("ssh-ed25519", blob(seed), f"fictional-{seed}").line


def make_folder(root: Path, entries: dict[str, str]) -> Path:
    folder = root / "ssh"
    folder.mkdir()
    (folder / "config").write_text("", encoding="ascii")
    for seed, (stem, content) in enumerate(entries.items(), start=1):
        path = folder / f"{stem}.pub"
        if content == "valid":
            path.write_text(key_line(seed) + "\n", "ascii")
        elif content == "invalid":
            path.write_text("not a key\n", "ascii")
        else:
            path.mkdir()
    return folder


def key_stems(entries: dict[str, str]) -> list[str]:
    """The stems K offers: a valid key under a name that names a private key."""
    return [
        stem
        for stem in sorted(entries, key=lambda stem: f"{stem}.pub")
        if entries[stem] == "valid" and stem.strip(".")
    ]


@settings(max_examples=50)
@given(FOLDERS)
def test_public_key_files_lists_only_valid_keys_that_name_a_private_key(
    entries: dict[str, str],
) -> None:
    with tempfile.TemporaryDirectory() as root:
        folder = make_folder(Path(root), entries)

        found = public_key_files(folder)

    assert found == [folder / f"{stem}.pub" for stem in key_stems(entries)]


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=50)
@given(FOLDERS)
def test_k_offers_the_folder_keys_whatever_pub_names_sit_beside_them(
    entries: dict[str, str],
) -> None:
    app = SSHWorkbenchApp((BOX,))
    with tempfile.TemporaryDirectory() as root:
        folder = make_folder(Path(root), entries)

        choices = app._key_choices(BOX, None, folder)

    stems = key_stems(entries)
    assert [(choice.private, choice.label) for choice in choices] == [
        *((folder / stem, f"{stem}.pub") for stem in stems),
        (folder / "id_ed25519_box", "Create a new key: id_ed25519_box"),
    ]
