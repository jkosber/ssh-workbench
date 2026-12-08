"""K never offers to create a key over a name that is already taken.

"Create a new key" is offered only when neither `id_ed25519_<id>` nor its
`.pub` name is an entry in the SSH folder. A dangling symbolic link is one:
`ssh-keygen -f` would write the new key where the link points (not checked
here: tests never run ssh-keygen). Fictional data in a temporary folder only.
"""

import os
from pathlib import Path

import pytest

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine

BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))


def dangling_link(link: Path, pointer: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """link as a link to pointer, which does not exist. Where this account may
    not create links (some Windows accounts), link is an empty file that is
    missing when followed, as a dangling link is."""
    try:
        os.symlink(pointer, link)
    except OSError:
        link.write_bytes(b"")
        real_exists = os.path.exists
        real_path_exists = Path.exists
        monkeypatch.setattr(
            os.path, "exists", lambda path: Path(path) != link and real_exists(path)
        )
        monkeypatch.setattr(
            Path,
            "exists",
            lambda self, *, follow_symlinks=True: (
                (not follow_symlinks or self != link)
                and real_path_exists(self, follow_symlinks=follow_symlinks)
            ),
        )


@pytest.mark.parametrize("name", ["id_ed25519_box", "id_ed25519_box.pub"])
def test_create_is_not_offered_over_a_dangling_link(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / ".ssh"
    folder.mkdir()
    dangling_link(folder / name, tmp_path / "elsewhere" / name, monkeypatch)
    assert os.path.lexists(folder / name)
    assert not (folder / name).exists()
    choices = SSHWorkbenchApp._key_choices(None, BOX, None, folder)
    assert [choice.label for choice in choices if choice.create] == []
