"""Invariants of the SSH config reader, on fictional SSH folders in temporary
directories: what a Host name can be, which lines count and which files an
Include may reach."""

import fnmatch
import itertools
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import is_valid_ssh_alias
from ssh_workbench.sshconfig import host_names

# Every character str.splitlines breaks a line at. OpenSSH breaks only at "\n",
# so these tests keep the others out of a line; what the others do is in
# test_prop_sshconfig_openssh_lines.py.
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
# The never-opened Include names, as sshconfig._NEVER_READ lists them.
KEY_NAMES = (
    "id_*",
    "*.pub",
    "*.pem",
    "*.ppk",
    "*.key",
    "known_hosts*",
    "authorized_keys*",
)
EXPORT_NAME = "ssh-workbench.config"
READ_BYTES = Path.read_bytes


def key_like(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in KEY_NAMES)


@contextmanager
def recorded_reads() -> Iterator[list[Path]]:
    """Each file the reader opens, in order; the reads still return the bytes."""
    reads: list[Path] = []

    def record(path: Path) -> bytes:
        reads.append(path)
        return READ_BYTES(path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_bytes", record)
        yield reads


def names_and_reads(
    folder: Path, skip: Path | None = None
) -> tuple[list[str], list[str]]:
    with recorded_reads() as reads:
        names = host_names(folder, skip=skip)
    return names, [str(path.relative_to(folder.parent)) for path in reads]


def assert_names_are_aliases(names: list[str]) -> None:
    assert len(names) == len(set(names))
    for name in names:
        assert is_valid_ssh_alias(name), name
        assert not name.startswith("-")
        assert not any(character in name for character in "*?!")


# Host words: letters, a dash that would start an option, pattern and quote
# characters, a comment mark, "=", a dot and a non-ASCII letter.
WORD_ALPHABET = 'a-*!?"#=.é_'
HOST_LINES = st.builds(
    lambda keyword, separator, words: keyword + separator + " ".join(words),
    st.sampled_from(["Host", "host", "HOST", "  Host", "\tHost"]),
    st.sampled_from([" ", "\t", "=", " = "]),
    st.lists(st.text(WORD_ALPHABET, min_size=1, max_size=5), min_size=1, max_size=3),
)
OTHER_KEYWORDS = [
    "HostName",
    "Hostkeyalias",
    "User",
    "Port",
    "IdentityFile",
    "Match",
    "ProxyCommand",
    "ProxyJump",
    "LocalForward",
    "SetEnv",
    "RemoteCommand",
    "Includes",
]
VALUES = st.one_of(
    st.text(st.characters(codec="utf-8", exclude_characters=LINE_BREAKS), max_size=16),
    st.sampled_from(["Include extra.conf", "Host leaked", "host=leaked", "Include *"]),
)
OTHER_LINES = st.one_of(
    st.builds(
        lambda indent, keyword, separator, value: indent + keyword + separator + value,
        st.sampled_from(["", "  ", "\t"]),
        st.sampled_from(OTHER_KEYWORDS),
        st.sampled_from([" ", "\t", "=", " = "]),
        VALUES,
    ),
    VALUES.map(lambda value: "#" + value),
    st.sampled_from(["", "   ", "\t"]),
)


def write_folder(root: Path, files: dict[str, str]) -> Path:
    folder = root / ".ssh"
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


@st.composite
def interleaved(draw, lines: list[str]) -> list[str]:
    """lines with other-keyword, comment and blank lines inserted anywhere."""
    result = list(lines)
    for other in draw(st.lists(OTHER_LINES, max_size=6)):
        result.insert(draw(st.integers(0, len(result))), other)
    return result


@given(
    config=st.lists(HOST_LINES, max_size=4),
    extra=st.lists(HOST_LINES, max_size=3),
    data=st.data(),
)
def test_lines_other_than_host_and_include_change_nothing(
    config: list[str], extra: list[str], data: st.DataObject
) -> None:
    config = [*config, "Include extra.conf"]
    noisy_config = data.draw(interleaved(config))
    noisy_extra = data.draw(interleaved(extra))
    with tempfile.TemporaryDirectory() as root:
        plain = write_folder(
            Path(root) / "plain",
            {
                "config": "\n".join(config),
                "extra.conf": "\n".join(extra),
                "leaked": "Host leaked-file\n",
            },
        )
        noisy = write_folder(
            Path(root) / "noisy",
            {
                "config": "\n".join(noisy_config),
                "extra.conf": "\n".join(noisy_extra),
                "leaked": "Host leaked-file\n",
            },
        )

        assert names_and_reads(noisy) == names_and_reads(plain)


def test_every_host_word_up_to_three_characters_gives_only_aliases() -> None:
    """Bounded: every word over WORD_ALPHABET plus space, tab and NUL, of
    length 0 to 3, after Host, in one file."""
    alphabet = WORD_ALPHABET + " \t\x00"
    words = [
        "".join(letters)
        for length in range(4)
        for letters in itertools.product(alphabet, repeat=length)
    ]
    with tempfile.TemporaryDirectory() as root:
        folder = write_folder(
            Path(root), {"config": "".join(f"Host {word}\n" for word in words)}
        )
        names, reads = names_and_reads(folder)
    assert_names_are_aliases(names)
    # A relative path prints with the system's separator.
    assert reads == [str(Path(".ssh", "config"))]
    # Every plain alias word is kept, so the filter takes only what it must.
    assert set(names) == {word for word in words if is_valid_ssh_alias(word)}


@given(
    st.binary(max_size=200).filter(lambda data: not set(data) & set(b"/\\~"))
    | st.lists(
        st.one_of(HOST_LINES, OTHER_LINES, st.text(WORD_ALPHABET + " \t\x00\r")),
        max_size=6,
    ).map(lambda lines: "\n".join(lines).encode())
)
def test_any_config_bytes_give_unique_aliases_and_never_raise(config: bytes) -> None:
    """No path separator or ~ is drawn, so an Include stays in the fictional folder."""
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / ".ssh"
        folder.mkdir()
        (folder / "config").write_bytes(config)

        names, _ = names_and_reads(folder)

    assert_names_are_aliases(names)


# A fictional SSH folder: ordinary includes, key files under their usual names,
# Workbench's generated file, an oversized file, and links to each kind.
FILES = {
    "a.conf": "Host a-host",
    "b.conf": "Host b-host",
    "sub/c.conf": "Host c-host",
    "id_work": "Host leaked-key",
    "work.pem": "Host leaked-pem",
    "Known_Hosts": "Host leaked-known",
    "authorized_keys2": "Host leaked-authorized",
    "keys.PUB": "Host leaked-pub",
    "server.KEY": "Host leaked-key2",
    "putty.ppk": "Host leaked-ppk",
    EXPORT_NAME: "Host leaked-generated",
}
LINKS = {
    "hosts.conf": "id_work",
    "chain.conf": "hosts.conf",
    "loop.conf": "config",
    "gen.conf": EXPORT_NAME,
    "out.conf": "../outside.conf",
}
INCLUDE_WORDS = [
    *FILES,
    *LINKS,
    "big.conf",
    "*",
    "*.conf",
    "sub/*",
    "missing.conf",
    "~/.ssh/a.conf",
    "~/outside.conf",
    "~/.ssh/*",
    "~",
    "~/",
    "$HOME/.ssh/config",
    "%d/.ssh/config",
    "../outside.conf",
    '"a.conf"',
    "OUTSIDE",
]


@st.composite
def ssh_trees(draw) -> dict[str, list[str]]:
    """The Include and Host lines of config, a.conf, b.conf and sub/c.conf."""
    words = st.sampled_from(INCLUDE_WORDS)
    line = st.one_of(
        st.lists(words, min_size=1, max_size=2).map(lambda w: "Include " + " ".join(w)),
        st.sampled_from(["Host kept-1", "Host kept-2"]),
    )
    return {
        name: draw(st.lists(line, max_size=4))
        for name in ("config", "a.conf", "b.conf", "sub/c.conf")
    }


@contextmanager
def links_or_stand_ins() -> Iterator[Callable[[Path, str], None]]:
    """A function that links a path to a target named relative to it. Where
    this account may not create links (some Windows accounts), the path holds
    its final target's text and resolves to that target, as a link to it does."""
    real_resolve = Path.resolve
    stand_ins: dict[Path, Path] = {}

    def link(path: Path, target: str) -> None:
        try:
            os.symlink(target, path)
        except OSError:
            found = real_resolve(path.parent / target)
            found = stand_ins.get(found, found)
            path.write_bytes(found.read_bytes())
            stand_ins[real_resolve(path)] = found

    def resolve(self: Path, strict: bool = False) -> Path:
        found = real_resolve(self, strict)
        return stand_ins.get(found, found)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "resolve", resolve)
        yield link


def build(
    root: Path,
    tree: dict[str, list[str]],
    home_name: str,
    link: Callable[[Path, str], None],
) -> Path:
    folder = root / ".ssh"
    for name, text in FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text + "\n", encoding="utf-8")
    # One byte over the limit; the rest of the file is a sparse hole.
    (folder / "big.conf").write_text("Host leaked-big\n#", encoding="utf-8")
    os.truncate(folder / "big.conf", 1_000_001)
    (root / "outside.conf").write_text("Host outside-host\n", encoding="utf-8")
    for name, lines in tree.items():
        text = "\n".join(
            line.replace("OUTSIDE", str(root / "outside.conf")) for line in lines
        )
        (folder / name).write_text(text + f"\nHost from-{name.replace('/', '-')}\n")
    for name, target in LINKS.items():
        link(folder / name, target)
    # A home folder that a ~ resolved through HOME would reach.
    home = root.parent / home_name
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "config").write_text("Host leaked-home\n", encoding="utf-8")
    (home / ".ssh" / "a.conf").write_text("Host leaked-home-a\n", encoding="utf-8")
    (home / "outside.conf").write_text("Host leaked-home-out\n", encoding="utf-8")
    return folder


@given(ssh_trees())
def test_an_include_reaches_only_ordinary_files_once_and_never_the_home(
    tree: dict[str, list[str]],
) -> None:
    """Every file read is config or an Include target whose name and resolved
    name are not key-like, at most 1 MB, not Workbench's generated file, read
    once; the result is the same whatever HOME and Path.home say."""
    results = []
    with tempfile.TemporaryDirectory() as root, links_or_stand_ins() as link:
        for home_name in ("home-one", "home-two"):
            work = Path(root) / f"under-{home_name}" / "workspace"
            work.mkdir(parents=True)
            folder = build(work, tree, home_name, link)
            home = work.parent / home_name
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("HOME", str(home))
                patch.setenv("USERPROFILE", str(home))
                patch.setattr(Path, "home", lambda: home)
                with recorded_reads() as reads:
                    names = host_names(folder, skip=folder / EXPORT_NAME)

            resolved = [path.resolve() for path in reads]
            assert reads[0] == folder / "config"
            assert len(resolved) == len(set(resolved))
            for path, target in zip(reads, resolved, strict=True):
                assert not key_like(path.name) and not key_like(target.name), path
                assert target != (folder / EXPORT_NAME).resolve()
                assert target.stat().st_size <= 1_000_000
                assert target.is_relative_to(work.resolve()), target
            assert not [name for name in names if name.startswith("leaked")]
            assert_names_are_aliases(names)
            results.append((names, [str(path.relative_to(work)) for path in reads]))
    assert results[0] == results[1]
