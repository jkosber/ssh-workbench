"""K for an alias: a choice says the SSH config doesn't name its key only when
the config is known not to name it.

For any SSH folder holding some fictional keys, and any answer from `ssh -G`
(none at all, or a list of IdentityFile values in the forms Workbench reads),
each choice K offers is: unannotated, with the agent hint only when the config
names it by its .pub alone, when the config names its key, the key Create would
make included; annotated with the unnamed-key note when the config is read and
doesn't name it; and annotated with the unread-config note, never the
unnamed-key one, when `ssh -G` gives no answer. Everything is fictional and
substituted: no real ssh, ssh-keygen, key, SSH folder or machine file.
"""

import base64
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.status import AliasTarget

GARDEN = Machine("garden", "Garden", alias="garden-host")
NEW = "id_ed25519_garden"
NAMES = ("id_a", "id_b", NEW, "id_other")
# How an IdentityFile value from ssh -G can name a key in the SSH folder; "~" is
# the folder's parent, as Workbench reads it when the folder is overridden.
FORMS = (
    "~/ssh/{name}",
    "~/ssh/{name}.pub",
    "~\\ssh\\{name}",
    "{folder}/{name}",
    "{folder}/{name}.pub",
    # Neither names a key: SSH's own tokens, and a relative path.
    "%d/ssh/{name}",
    "ssh/{name}",
)
UNREAD = (
    "Your SSH config couldn't be read for garden-host, so Workbench can't tell "
    "whether it names this key."
)
UNNAMED = "Your SSH config doesn't name this key for garden-host."


def public_line(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return f"ssh-ed25519 {base64.b64encode(data).decode()} fictional-{seed}\n"


@dataclass(frozen=True)
class Scene:
    """The SSH folder's key files, and ssh -G's answer for K."""

    publics: frozenset[str]
    privates: frozenset[str]
    # None: ssh -G gave no answer.
    identity_files: tuple[tuple[str, str], ...] | None
    identities_only: bool


forms_and_names = st.tuples(st.sampled_from(FORMS), st.sampled_from(NAMES))


def scenes(identity_files: st.SearchStrategy) -> st.SearchStrategy[Scene]:
    return st.builds(
        Scene,
        publics=st.frozensets(st.sampled_from(NAMES)),
        privates=st.frozensets(st.sampled_from(NAMES)),
        identity_files=identity_files,
        identities_only=st.booleans(),
    )


read_scenes = scenes(st.lists(forms_and_names, max_size=4).map(tuple))
unread_scenes = scenes(st.none())


def lay_out(folder: Path, scene: Scene) -> None:
    for name in NAMES:
        for path, wanted, text in (
            (folder / f"{name}.pub", name in scene.publics, None),
            (folder / name, name in scene.privates, "fictional private half\n"),
        ):
            if wanted:
                seed = NAMES.index(name) + 1
                path.write_text(text or public_line(seed), encoding="ascii")
            else:
                path.unlink(missing_ok=True)


def values(folder: Path, scene: Scene) -> tuple[str, ...]:
    return tuple(
        form.format(name=name, folder=folder)
        for form, name in scene.identity_files or ()
    )


def named(scene: Scene, *, by_key: bool) -> set[str]:
    """The key names the config names; by_key leaves out a value naming a .pub."""
    return {
        name
        for form, name in scene.identity_files or ()
        if form.startswith(("~", "{folder}")) and not (by_key and form.endswith(".pub"))
    }


def identity_value(private: Path) -> str:
    value = str(private)
    return f'"{value}"' if " " in value else value


def agent_hint(private: Path) -> str:
    return (
        f"Your SSH config names {private.name}.pub for garden-host, which SSH uses "
        "only through an agent that holds the key; without one, add this line "
        f"under Host garden-host: IdentityFile {identity_value(private)}"
    )


def check(folder: Path, scene: Scene, choices) -> None:
    offered = {choice.private.name for choice in choices}
    creates = [choice for choice in choices if choice.create]
    create_offered = NEW not in scene.privates and NEW not in scene.publics
    assert [choice.private.name for choice in creates] == (
        [NEW] if create_offered else []
    )
    assert offered == scene.publics | ({NEW} if create_offered else set())
    names = named(scene, by_key=False)
    by_key = named(scene, by_key=True)
    for choice in choices:
        assert choice.private == folder / choice.private.name
        texts = (choice.note, choice.hint, choice.failed_hint)
        if scene.identity_files is None:
            assert choice.note == UNREAD, choice
            assert choice.failed_hint is None, choice
            assert not any(text and UNNAMED in text for text in texts), choice
        elif choice.private.name in names:
            failed = (
                None if choice.private.name in by_key else agent_hint(choice.private)
            )
            assert texts == (None, None, failed), choice
        else:
            line = f"IdentityFile {identity_value(choice.private)}"
            assert choice.note is not None and choice.note.startswith(UNNAMED), choice
            assert choice.note.endswith(line), choice
            assert choice.hint is not None and choice.hint.endswith(line), choice
            assert choice.failed_hint is None, choice


def key_choices(scene: Scene):
    """The choices K's picker offers for the alias, as K computes them from the
    SSH folder and ssh -G's answer."""
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        folder = Path(temporary) / "ssh"
        folder.mkdir()
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        lay_out(folder, scene)
        target = (
            None
            if scene.identity_files is None
            else AliasTarget(
                "192.0.2.10",
                22,
                proxied=False,
                user="dev",
                identity_files=values(folder, scene),
                identities_only=scene.identities_only,
            )
        )
        app = SSHWorkbenchApp((GARDEN,))
        return folder, app._key_choices(GARDEN, target, folder)


@pytest.mark.usefixtures("no_external_actions")
@given(read_scenes)
def test_k_gives_the_unnamed_key_note_only_to_a_key_the_config_does_not_name(
    scene: Scene,
) -> None:
    folder, choices = key_choices(scene)
    check(folder, scene, choices)


@pytest.mark.usefixtures("no_external_actions")
@given(unread_scenes)
def test_k_says_the_config_was_not_read_on_every_choice_when_ssh_g_fails(
    scene: Scene,
) -> None:
    folder, choices = key_choices(scene)
    check(folder, scene, choices)
