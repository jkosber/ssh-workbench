"""Property: an SSH config line ends only at a line feed, as OpenSSH reads it.

str.splitlines also breaks at CR, VT, FF, FS, GS, RS, NEL and the Unicode line
and paragraph separators. OpenSSH 10.6p2 does not: `ssh -G -F` on a fictional
file holding `Host zz<separator>Include other` left Port at 22 for each of the
nine, while the same file with LF took the Port from `other`. So an Include
after one of them is part of the Host line, and its file is never read.
"""

from pathlib import Path

import pytest

from ssh_workbench.sshconfig import host_names

READ_BYTES = Path.read_bytes


@pytest.mark.parametrize(
    "separator",
    ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"],
    ids=lambda s: f"U+{ord(s):04X}",
)
def test_an_include_inside_one_openssh_line_is_never_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    folder = tmp_path / ".ssh"
    folder.mkdir()
    (folder / "config").write_bytes(f"Host zz{separator}Include other.conf\n".encode())
    (folder / "other.conf").write_text("Host from-other\n", encoding="utf-8")
    reads: list[str] = []

    def record(path: Path) -> bytes:
        reads.append(path.name)
        return READ_BYTES(path)

    monkeypatch.setattr(Path, "read_bytes", record)

    names = host_names(folder)

    assert reads == ["config"]
    assert "from-other" not in names
