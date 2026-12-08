"""Property: words in an SSH config line end only at a space or a tab, as in OpenSSH.

OpenSSH 10.6p2, `ssh -G -F` on fictional files: `Include zz<c>/abs/other` and
`Host zz<c>yy` are one argument each when <c> is CR, VT, FF, FS, GS, RS, NEL or
the Unicode line or paragraph separator, so the Include reads no file and the
Host line names no host `zz`. After the keyword a CR also separates
(`Host<CR>zz` is a Host line); with any of the others the keyword is unknown.
Python's whitespace class matches all nine.
"""

from pathlib import Path

import pytest

from ssh_workbench.exports import include_present
from ssh_workbench.sshconfig import host_names

SEPARATORS = ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
READ_BYTES = Path.read_bytes


def code(separator: str) -> str:
    return f"U+{ord(separator):04X}"


def names_and_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> tuple[list[str], list[str]]:
    folder = tmp_path / ".ssh"
    folder.mkdir()
    (folder / "config").write_bytes(f"{text}\n".encode())
    (folder / "other.conf").write_text("Host from-other\n", encoding="utf-8")
    reads: list[str] = []

    def record(path: Path) -> bytes:
        reads.append(path.name)
        return READ_BYTES(path)

    monkeypatch.setattr(Path, "read_bytes", record)
    return host_names(folder), reads


@pytest.mark.parametrize("separator", SEPARATORS, ids=code)
def test_an_include_path_is_one_word_across_other_whitespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    text = f"Include zz{separator}other.conf"
    assert names_and_reads(tmp_path, monkeypatch, text) == ([], ["config"])


@pytest.mark.parametrize("separator", SEPARATORS, ids=code)
def test_a_host_pattern_is_one_word_across_other_whitespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    text = f"Host zz{separator}yy"
    assert names_and_reads(tmp_path, monkeypatch, text) == ([], ["config"])


@pytest.mark.parametrize("separator", SEPARATORS, ids=code)
def test_only_a_carriage_return_also_ends_the_keyword(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    names, _ = names_and_reads(tmp_path, monkeypatch, f"Host{separator}zz")
    assert names == (["zz"] if separator == "\r" else [])


@pytest.mark.parametrize("separator", [" ", "\t"], ids=["space", "tab"])
def test_a_space_or_a_tab_ends_a_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    text = f"Host zz{separator}yy\nInclude{separator}other.conf"
    assert names_and_reads(tmp_path, monkeypatch, text) == (
        ["zz", "yy", "from-other"],
        ["config", "other.conf"],
    )


@pytest.mark.parametrize("separator", SEPARATORS, ids=code)
def test_include_present_reads_one_word_across_other_whitespace(separator: str) -> None:
    assert include_present(f"Include x{separator}ssh-workbench.config\n") is False
