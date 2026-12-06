"""Implicit invariants of exports.py, as properties; temporary folders only.

Each example makes its own temporary folder: a function-scoped fixture would be
shared by every example of a test.
"""

import os
import re
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.config import (
    Machine,
    is_valid_address,
    is_valid_key_path,
    is_valid_machine_id,
    is_valid_ssh_alias,
    is_valid_user,
)
from ssh_workbench.exports import (
    BACKUP_NAME,
    EXPORT_NAME,
    INCLUDE_LINE,
    ExportError,
    _key_value,
    _owner,
    add_include,
    format_exports,
    include_present,
    write_exports,
)
from ssh_workbench.sshconfig import host_names

POSIX = os.name == "posix"
BOM = b"\xef\xbb\xbf"


@contextmanager
def folder() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="inv-exports-") as name:
        yield Path(name)


def listing(path: Path) -> list[str]:
    return sorted(item.name for item in path.iterdir())


def unescape(text: str) -> str:
    """OpenSSH's reading of %% in IdentityFile, left to right."""
    return re.sub("%%", "%", text)


def ssh_lines(text: str) -> list[tuple[str, list[str]]]:
    """The directives an OpenSSH-like reader sees: only LF ends a line, `#`
    starts a comment, words split on spaces and tabs outside double quotes."""
    directives = []
    for raw in text.split("\n"):
        line = raw.strip(" \t\r")
        if not line or line.startswith("#"):
            continue
        words = [
            quoted if quoted is not None else plain
            for quoted, plain in (
                match.groups() for match in re.finditer(r'"([^"]*)"|([^ \t"]+)', line)
            )
        ]
        directives.append((words[0].lower(), words[1:]))
    return directives


ids = st.from_regex(r"[a-z0-9]+(?:-[a-z0-9]+)*", fullmatch=True).filter(
    is_valid_machine_id
)
users = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]*", fullmatch=True).filter(
    is_valid_user
)
label = st.from_regex(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,8}[A-Za-z0-9])?", fullmatch=True)
hostnames = st.lists(label, min_size=1, max_size=3).map(".".join)
addresses = st.one_of(st.ip_addresses().map(str), hostnames).filter(is_valid_address)
segment = st.text(
    # Printable characters, as the loader requires, plus a few the key rule
    # treats specially.
    st.characters(exclude_categories=("C", "Z"), exclude_characters='"%')
    | st.sampled_from(" .$~"),
    min_size=1,
    max_size=8,
)
keys = st.builds(
    lambda root, parts, sep: root + sep.join(parts),
    st.sampled_from(["~/", "~\\", "/", "C:\\", "\\\\server\\share\\"]),
    st.lists(segment, min_size=1, max_size=3),
    st.sampled_from(["/", "\\"]),
).filter(is_valid_key_path)


@st.composite
def machines(draw: st.DrawFn) -> Machine:
    identifier = draw(ids)
    if draw(st.booleans()):
        alias = draw(st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]*", fullmatch=True))
        assert is_valid_ssh_alias(alias)
        # export_alias on an alias machine: the loader refuses it, but the
        # generator still skips it.
        return Machine(
            identifier, "Alias", alias=alias, export_alias=draw(st.booleans())
        )
    return Machine(
        identifier,
        "Direct",
        user=draw(st.none() | users),
        addresses=tuple(draw(st.lists(addresses, min_size=1, max_size=2, unique=True))),
        port=draw(st.none() | st.integers(1, 65535)),
        key=draw(st.none() | keys),
        export_alias=draw(st.booleans()),
    )


machine_lists = st.lists(machines(), max_size=4, unique_by=lambda m: m.id)
SOURCE = Path("/fictional/machines.toml")


def expected_block(machine: Machine) -> list[tuple[str, list[str]]]:
    block = [("host", [machine.id]), ("hostname", [machine.addresses[0]])]
    if machine.user is not None:
        block.append(("user", [machine.user]))
    if machine.port is not None:
        block.append(("port", [str(machine.port)]))
    block.append(("hostkeyalias", [machine.id]))
    if machine.key is not None:
        block.append(("identityfile", [machine.key.replace("\\", "/")]))
        block.append(("identitiesonly", ["yes"]))
    return block


@given(machine_lists)
def test_inv_generated_file_reads_back_as_the_exported_machines(
    listed: list[Machine],
) -> None:
    """Every loader-valid machine list is exported without refusal, and an
    OpenSSH-like reader gets back exactly one Host block per exported direct
    machine, in order, each value one word equal to the machine's field."""
    text = format_exports(listed, SOURCE)

    directives = ssh_lines(text)
    exported = [m for m in listed if m.export_alias and m.alias is None]
    expected = [line for m in exported for line in expected_block(m)]
    got = [
        (keyword, [unescape(w) for w in words] if keyword == "identityfile" else words)
        for keyword, words in directives
    ]
    assert got == expected
    assert "\\" not in "".join(w for _, words in directives for w in words)
    assert "\r" not in text


@settings(max_examples=40)
@given(machine_lists)
def test_inv_included_file_gives_only_exported_names(listed: list[Machine]) -> None:
    """Through the user's one Include line, the generated file contributes
    exactly the exported IDs to host_names; skipping it leaves only the user's."""
    with folder() as ssh:
        # Uppercase and _ never occur in a machine ID, so the names can't clash.
        config = f"{INCLUDE_LINE}\nHost Mine_1\n"
        (ssh / "config").write_text(config, encoding="utf-8")
        (ssh / EXPORT_NAME).write_text(format_exports(listed, SOURCE), encoding="utf-8")

        exported = [m.id for m in listed if m.export_alias and m.alias is None]
        assert host_names(ssh) == [*exported, "Mine_1"]
        assert host_names(ssh, skip=ssh / EXPORT_NAME) == ["Mine_1"]


source_names = st.text(
    st.characters(exclude_characters="/\x00"), min_size=1, max_size=12
)


@given(source_names)
def test_inv_header_is_three_comment_lines_and_names_the_source(name: str) -> None:
    """For every machine file path: refused exactly when it holds a control
    character or a surrogate; otherwise the header is three LF lines, each a
    comment to SSH, and the owner line reads back as the exact path."""
    source = Path("/fictional") / name / "machines.toml"
    bad = any(
        ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in str(source)
    )
    try:
        text = format_exports([], source)
    except ExportError:
        assert bad
        return
    assert not bad
    lines = text.split("\n")
    assert len(lines) == 4 and lines[3] == ""
    assert all(line.startswith("#") for line in lines[:3])
    assert ssh_lines(text) == []
    assert lines[1] == f"# Machine file: {source}"


direct = st.sampled_from(
    [
        Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True),
        Machine("lab", "Lab", addresses=("192.0.2.61",), port=2222, export_alias=True),
        Machine("quiet", "Quiet", addresses=("192.0.2.62",)),
        Machine("garden", "Garden", alias="garden-host"),
    ]
)
operations = st.lists(
    st.tuples(
        st.integers(0, 1), st.lists(direct, max_size=3, unique_by=lambda m: m.id)
    ),
    min_size=1,
    max_size=6,
)
USER_CONFIG = b"Host mine\n    HostName 192.0.2.10\n"


@given(operations, st.sampled_from(["a b", "dir\u2028tail", "caf\u00e9", "x\x85y"]))
def test_inv_write_exports_follows_its_owner_model(
    ops: list[tuple[int, list[Machine]]], name: str
) -> None:
    """Over any sequence of saves from two machine files: the first file to
    export owns the generated file for good, its content is always
    format_exports of the owner's last save, the other file's exports raise and
    change nothing, and nothing else in the SSH folder is ever written."""
    with folder() as base:
        ssh = base / "ssh"
        ssh.mkdir()
        (ssh / "config").write_bytes(USER_CONFIG)
        sources = [base / name / "machines.toml", base / "other" / "machines.toml"]
        generated = ssh / EXPORT_NAME
        owner: int | None = None
        content: bytes | None = None
        for index, listed in ops:
            exported = any(m.export_alias for m in listed)
            if owner is not None and owner != index:
                if exported:
                    with pytest.raises(ExportError):
                        write_exports(ssh, listed, sources[index])
                else:
                    write_exports(ssh, listed, sources[index])
            else:
                write_exports(ssh, listed, sources[index])
                if owner is not None or exported:
                    owner = index
                    content = format_exports(listed, sources[index]).encode("utf-8")
            if content is None:
                assert not generated.exists()
            else:
                assert generated.read_bytes() == content
                assert _owner(generated) == str(sources[owner])
                if POSIX:
                    assert stat.S_IMODE(generated.stat().st_mode) == 0o600
            assert (ssh / "config").read_bytes() == USER_CONFIG
            assert set(listing(ssh)) <= {"config", EXPORT_NAME}
            assert listing(base) == sorted(["ssh"])


@settings(max_examples=30)
@given(machine_lists)
def test_inv_rewrite_is_idempotent(listed: list[Machine]) -> None:
    """Saving the same machines again leaves the generated file byte-identical."""
    with folder() as base:
        ssh, source = base / "ssh", base / "machines.toml"
        write_exports(ssh, listed, source)
        first = (
            (ssh / EXPORT_NAME).read_bytes() if (ssh / EXPORT_NAME).exists() else None
        )
        write_exports(ssh, listed, source)
        second = (
            (ssh / EXPORT_NAME).read_bytes() if (ssh / EXPORT_NAME).exists() else None
        )
        assert first == second
        assert (first is not None) == any(m.export_alias for m in listed)


config_bytes = st.one_of(
    st.binary(max_size=40),
    st.lists(
        st.sampled_from(
            [
                BOM,
                b"\r\n",
                b"\n",
                b"\r",
                b"Host a",
                b"Include x",
                b"\x00",
                b"\xff",
                b" ",
                b"#",
            ]
        ),
        max_size=8,
    ).map(b"".join),
)


@given(config_bytes, st.sampled_from([0o600, 0o640, 0o644, 0o700]))
def test_inv_add_include_changes_only_the_first_line(
    original: bytes, mode: int
) -> None:
    """For every writable config: the result is the BOM (if any), the line and
    the file's own newline, then every original byte after the BOM; the backup
    is the original; the mode is kept; nothing else appears in the folder; and
    the result is read as having the line, so the question is never asked again."""
    with folder() as ssh:
        config = ssh / "config"
        config.write_bytes(original)
        config.chmod(mode)

        add_include(config)

        bom = BOM if original.startswith(BOM) else b""
        newline = b"\r\n" if b"\r\n" in original else b"\n"
        updated = config.read_bytes()
        assert updated == bom + INCLUDE_LINE.encode() + newline + original[len(bom) :]
        assert (ssh / BACKUP_NAME).read_bytes() == original
        if POSIX:
            assert stat.S_IMODE(config.stat().st_mode) == mode
        assert listing(ssh) == sorted(["config", BACKUP_NAME])
        assert include_present(updated.decode("utf-8", "replace"))


# Creating a real link needs a privilege a Windows account may lack.
REFUSALS = ["link", "dangling link", "read-only"] if POSIX else ["read-only"]


@given(config_bytes, st.sampled_from(REFUSALS))
def test_inv_a_refused_config_is_never_touched(original: bytes, kind: str) -> None:
    """A linked or read-only config raises ExportError and leaves every file,
    the link's target included, as it was, with no backup and no temp file."""
    with folder() as ssh:
        config, target = ssh / "config", ssh / "real-config"
        if kind == "read-only":
            config.write_bytes(original)
            config.chmod(0o444)
        else:
            if kind == "link":
                target.write_bytes(original)
            config.symlink_to(target.name)
        before = listing(ssh)
        try:
            with pytest.raises(ExportError):
                add_include(config)
        finally:
            if kind == "read-only":
                config.chmod(0o600)
        assert listing(ssh) == before
        if kind == "read-only":
            assert config.read_bytes() == original
        elif kind == "link":
            assert config.is_symlink() and target.read_bytes() == original


@given(st.text(max_size=12))
def test_inv_key_value_escapes_and_reads_back(key: str) -> None:
    """Refused exactly when the key holds a quote or a C0/DEL control; otherwise
    the quoted value holds no quote, backslash or control, and OpenSSH's %%
    reading gives back the key with / for \\."""
    machine = Machine(
        "box", "Box", addresses=("192.0.2.60",), key=key, export_alias=True
    )
    bad = any(c == '"' or ord(c) < 32 or ord(c) == 127 for c in key)
    try:
        value = _key_value(machine)
    except ExportError:
        assert bad
        return
    assert not bad
    assert not any(c in '"\\' or ord(c) < 32 or ord(c) == 127 for c in value)
    assert unescape(value) == key.replace("\\", "/")
