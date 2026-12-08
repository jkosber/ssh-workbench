"""A configured `x.pub` names key `x` (fix 8ce31e6).

OpenSSH reads an IdentityFile that names a public key file as the key it
stands for, so key setup must too: `identity_paths` maps `x.pub` to `x`,
the picker offers `x.pub` as the key the config offers, and a named `x.pub`
that is missing lists key `x` as not listed. Everything is fictional: a fresh
temporary folder per example and made-up keys.
"""

import base64
import os
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.app import SSHWorkbenchApp, _unlisted_keys
from ssh_workbench.config import Machine
from ssh_workbench.keys import PublicKey, identity_paths
from ssh_workbench.status import AliasTarget

GARDEN = Machine("garden", "Garden", alias="garden-host")
# Paths only: identity_paths never touches the file system.
HOME = Path(tempfile.gettempdir()) / "fictional-home"
FOLDER = HOME / ".ssh"
ABSOLUTE = Path(tempfile.gettempdir()) / "fictional-keys"
# How a config value starts, and the folder it then names.
PLACES = (
    ("~/.ssh/", FOLDER),
    ("~\\.ssh\\", FOLDER),
    ("~/keys/deep/", HOME / "keys" / "deep"),
    ("~\\keys\\", HOME / "keys"),
    (f"{ABSOLUTE}{os.sep}", ABSOLUTE),
)


def is_key_name(name: str) -> bool:
    # A name ending in .pub would itself be read as naming a key.
    return bool(name.strip(".")) and not name.endswith(".pub")


# Key names as a config writes them, without the .pub.
KEY_NAMES = st.text(alphabet="ab._-", min_size=1, max_size=6).filter(is_key_name)
# Names a file can have on every system CI runs on: Windows drops a final dot.
FILE_KEY_NAMES = st.text(alphabet="ab._-", min_size=1, max_size=6).filter(
    lambda name: is_key_name(name) and not name.endswith(".")
)
PUB_KINDS = ("none", "valid", "invalid")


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


def distinct(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


@settings(max_examples=50)
@given(
    st.lists(
        st.tuples(st.sampled_from(PLACES), KEY_NAMES, st.booleans()),
        min_size=1,
        max_size=6,
    )
)
def test_identity_paths_reads_a_named_pub_as_the_key_it_names(
    named: list[tuple[tuple[str, Path], str, bool]],
) -> None:
    values = [
        f"{start}{name}{'.pub' if pub else ''}" for (start, _), name, pub in named
    ]
    expected = list(dict.fromkeys(base / name for (_, base), name, _ in named))

    assert identity_paths(values, FOLDER) == expected


@st.composite
def key_folders(draw: st.DrawFn) -> tuple[dict[str, tuple[bool, str]], list[str]]:
    """Keys in the SSH folder, each with or without its private file and with
    no, a valid or an invalid .pub; and the config's IdentityFile values,
    each naming one of them by its private file or by its .pub."""
    names = draw(st.lists(FILE_KEY_NAMES, min_size=1, max_size=5, unique=True))
    files = {
        name: (draw(st.booleans()), draw(st.sampled_from(PUB_KINDS))) for name in names
    }
    named = draw(
        st.lists(
            st.tuples(st.sampled_from(names), st.booleans()), min_size=1, max_size=6
        )
    )
    values = [f"~/.ssh/{name}{'.pub' if pub else ''}" for name, pub in named]
    return files, values


def make_folder(root: Path, files: dict[str, tuple[bool, str]]) -> Path:
    folder = root / "home" / ".ssh"
    folder.mkdir(parents=True)
    for seed, (name, (private, pub)) in enumerate(files.items(), start=1):
        if private:
            (folder / name).write_text("fictional private half\n", "ascii")
        if pub == "valid":
            (folder / f"{name}.pub").write_text(key_line(seed) + "\n", "ascii")
        elif pub == "invalid":
            (folder / f"{name}.pub").write_text("not a key\n", "ascii")
    return folder


def named_keys(values: list[str]) -> list[str]:
    """The key each value names, once each, in the config's order."""
    return distinct(
        [value.removeprefix("~/.ssh/").removesuffix(".pub") for value in values]
    )


@settings(max_examples=50)
@given(key_folders())
def test_a_named_key_without_a_valid_pub_is_listed_however_the_config_names_it(
    drawn: tuple[dict[str, tuple[bool, str]], list[str]],
) -> None:
    files, values = drawn
    target = AliasTarget("192.0.2.10", 22, proxied=False, identity_files=tuple(values))
    with tempfile.TemporaryDirectory() as root:
        folder = make_folder(Path(root), files)

        unlisted = _unlisted_keys(target, folder)

    assert unlisted == [
        name
        for name in named_keys(values)
        if files[name][0] and files[name][1] != "valid"
    ]


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=40)
@given(key_folders())
def test_the_picker_offers_each_named_key_once_however_the_config_names_it(
    drawn: tuple[dict[str, tuple[bool, str]], list[str]],
) -> None:
    files, values = drawn
    target = AliasTarget("192.0.2.10", 22, proxied=False, identity_files=tuple(values))
    app = SSHWorkbenchApp((GARDEN,))
    with tempfile.TemporaryDirectory() as root:
        folder = make_folder(Path(root), files)

        choices = app._key_choices(GARDEN, target, folder)

    offered = [name for name in named_keys(values) if files[name][1] == "valid"]
    assert [(choice.private, choice.label) for choice in choices[: len(offered)]] == [
        (folder / name, f"{name}.pub (your SSH config offers this)") for name in offered
    ]
    privates = [choice.private for choice in choices]
    assert len(privates) == len(set(privates)), [c.label for c in choices]
