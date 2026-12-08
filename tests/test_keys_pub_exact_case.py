"""K lists a public key only under a name that ends in lower-case `.pub`.

A glob ignores case on Windows unless it is told otherwise, so `id_a.PUB` was
listed there. Taking `.pub` off the name then left the same file as its
private key, and the choice failed once it was picked. Fictional keys in a
temporary folder.
"""

import base64
import struct
from pathlib import Path

import pytest

from ssh_workbench.keys import PublicKey, public_key_files


def public_line(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), "a").line


def glob_as_on_windows(patch: pytest.MonkeyPatch) -> None:
    """Give Path.glob the default it has on Windows: case is ignored unless
    the caller says otherwise."""
    real_glob = Path.glob

    def glob(self: Path, pattern: str, *, case_sensitive: bool | None = None, **rest):
        if case_sensitive is None:
            case_sensitive = False
        return real_glob(self, pattern, case_sensitive=case_sensitive, **rest)

    patch.setattr(Path, "glob", glob)


@pytest.mark.parametrize(
    "windows_glob", [False, True], ids=["as here", "as on Windows"]
)
def test_only_a_lower_case_pub_name_is_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows_glob: bool
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    for name, seed in (("id_a.PUB", 1), ("id_b.pub", 2), ("id_c.Pub", 3)):
        (folder / name).write_text(public_line(seed) + "\n", "ascii")
    if windows_glob:
        glob_as_on_windows(monkeypatch)

    assert public_key_files(folder) == [folder / "id_b.pub"]
