"""Invariants of config.py that the SSH, export and link boundaries rely on.

Each property holds for every input Hypothesis draws: the loader's output
always passes the launch boundary's own predicates and argument template, a
formatted file always reads back as the same machines, errors never carry a
supplied value, and accepted URLs and `~` keys keep their shape. Fictional
values only; nothing here reads a file outside a temporary folder.
"""

import re
import tempfile
import traceback
from pathlib import Path, PurePosixPath
from unittest import mock
from urllib.parse import urlsplit

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    is_valid_address,
    is_valid_key_path,
    is_valid_machine_id,
    is_valid_port,
    is_valid_ssh_alias,
    is_valid_user,
    load_machines,
    parse_machines,
    validate_http_url,
)

MARKER = "qzx7private"
HOME = PurePosixPath("/home/dev")
SAFE = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")
HOSTILE = [
    "",
    " ",
    "-oProxyCommand=x",
    "--",
    "a b",
    "a@b",
    "a\nb",
    "%h",
    '"',
    "${HOME}",
    "a\x00",
    "é",
    MARKER,
]

# Text a UTF-8 file can hold: every code point but lone surrogates.
TEXT = st.text(st.characters(exclude_categories=["Cs"]), max_size=12)
LOWER = "abcdefghijklmnopqrstuvwxyz0123456789"
ALNUM = LOWER + LOWER.upper()[:26]
NAMES = TEXT.filter(str.strip)
# A link name is one line.
LINK_NAMES = NAMES.filter(lambda name: name.splitlines() == [name])


def token(first: str, rest: str) -> st.SearchStrategy[str]:
    """One character of `first`, then up to ten of `rest`."""
    return st.builds(str.__add__, st.sampled_from(first), st.text(rest, max_size=10))


IDS = st.lists(st.text(LOWER, min_size=1, max_size=6), min_size=1, max_size=3).map(
    "-".join
)
ALIASES = token(ALNUM, ALNUM + "._-")
USERS = token(ALNUM + "_", ALNUM + "._-")
LABELS = st.builds(
    lambda first, middle, last: first + middle + last,
    st.sampled_from(ALNUM),
    st.text(ALNUM + "_-", max_size=6),
    st.sampled_from(ALNUM),
)
HOSTNAMES = (
    st.lists(LABELS, min_size=1, max_size=4).map(".".join).filter(is_valid_address)
)
ADDRESSES = st.one_of(
    st.ip_addresses(v=4).map(str), st.ip_addresses(v=6).map(str), HOSTNAMES
)
KEY_PART = st.text(
    st.characters(
        exclude_categories=["Cc", "Cs", "Zl", "Zp"], exclude_characters="/\\"
    ),
    min_size=1,
    max_size=8,
)
KEYS = st.builds(
    lambda prefix, parts, separator: prefix + separator.join(parts),
    st.sampled_from(["~/", "~\\", "/", "C:\\", "C:/", "\\\\server\\share\\"]),
    st.lists(KEY_PART, min_size=1, max_size=3),
    st.sampled_from(["/", "\\"]),
).filter(is_valid_key_path)
URL_HOSTS = st.one_of(
    HOSTNAMES,
    st.ip_addresses(v=4).map(str),
    st.ip_addresses(v=6).map(lambda address: f"[{address}]"),
)
URLS = st.builds(
    lambda scheme, host, port, path: f"{scheme}://{host}{port}{path}",
    st.sampled_from(["http", "https", "HTTP", "Https"]),
    URL_HOSTS,
    st.one_of(st.just(""), st.integers(0, 65535).map(lambda port: f":{port}")),
    st.text("abc/?#&=%._~-", max_size=12).map(lambda path: "/" + path),
)


@st.composite
def machines(draw: st.DrawFn) -> list[Machine]:
    """Machines the loader accepts: unique IDs, addresses and link names."""
    identifiers = draw(st.lists(IDS, max_size=3, unique=True))
    records = []
    for identifier in identifiers:
        links = tuple(
            Link(name, url)
            for name, url in draw(
                st.lists(
                    st.tuples(LINK_NAMES, URLS), max_size=2, unique_by=lambda x: x[0]
                )
            )
        )
        if draw(st.booleans()):
            records.append(
                Machine(identifier, draw(NAMES), alias=draw(ALIASES), links=links)
            )
            continue
        records.append(
            Machine(
                identifier,
                draw(NAMES),
                user=draw(st.none() | USERS),
                addresses=tuple(
                    draw(st.lists(ADDRESSES, min_size=1, max_size=3, unique=True))
                ),
                port=draw(st.none() | st.integers(1, 65535)),
                key=draw(st.none() | KEYS),
                links=links,
                export_alias=draw(st.booleans()),
            )
        )
    return records


def toml(value: object) -> str:
    """A TOML value written independently of the module under test."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return '"' + "".join(toml_character(c) for c in value) + '"'
    if isinstance(value, list):
        return "[" + ", ".join(toml(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{toml(k)} = {toml(v)}" for k, v in value.items()) + "}"
    raise TypeError(type(value))


def toml_character(character: str) -> str:
    if character in '"\\':
        return "\\" + character
    if ord(character) < 32 or ord(character) == 127:
        return f"\\u{ord(character):04X}"
    return character


def as_table(machine: Machine) -> dict[str, object]:
    table: dict[str, object] = {"id": machine.id, "name": machine.name}
    if machine.alias is not None:
        table["alias"] = machine.alias
    else:
        table["addresses"] = list(machine.addresses)
        for field in ("user", "port", "key"):
            if getattr(machine, field) is not None:
                table[field] = getattr(machine, field)
        table["export_alias"] = machine.export_alias
    if machine.links:
        table["links"] = [
            {"name": link.name, "url": link.url} for link in machine.links
        ]
    return table


FIELD_VALUES = st.one_of(
    st.sampled_from(HOSTILE),
    TEXT,
    st.integers(-2, 70000),
    st.booleans(),
    st.lists(st.sampled_from(HOSTILE), max_size=2),
    ADDRESSES.map(lambda address: [address, address]),
)


@st.composite
def documents(draw: st.DrawFn) -> str:
    """A schema 2 document: valid machines, some with one field changed."""
    tables = [as_table(machine) for machine in draw(machines())]
    for table in tables:
        if draw(st.booleans()):
            field = draw(
                st.sampled_from(
                    ["id", "name", "alias", "user", "addresses", "port", "key"]
                    + ["export_alias", "links", "url", MARKER]
                )
            )
            value = draw(FIELD_VALUES)
            links = table.get("links")
            if field == "url" and isinstance(links, list):
                links[0]["url"] = value
            else:
                table[field] = value
    if len(tables) > 1 and draw(st.booleans()):
        tables[-1]["id"] = tables[0]["id"]
    return "schema_version = 2\nmachines = " + toml(tables) + "\n"


def expected_arguments(machine: Machine, address: str) -> list[str]:
    """The argument list for a direct machine, written apart from ssh.py."""
    arguments = ["-o", f"HostKeyAlias={machine.id}"]
    if machine.user is not None:
        arguments += ["-l", machine.user]
    if machine.port is not None:
        arguments += ["-p", str(machine.port)]
    if machine.key is not None:
        arguments += ["-i", ssh.key_argument(machine.key), "-o", "IdentitiesOnly=yes"]
    return [*arguments, "--", address]


@given(documents())
def test_every_loaded_machine_passes_the_launch_boundary(text: str) -> None:
    try:
        loaded = parse_machines(text)
    except ConfigError:
        return
    assert len({machine.id for machine in loaded}) == len(loaded)
    with mock.patch.object(Path, "home", return_value=HOME):
        for machine in loaded:
            assert is_valid_machine_id(machine.id)
            assert machine.name.strip()
            assert len({link.name for link in machine.links}) == len(machine.links)
            assert all(
                validate_http_url(link.url) == link.url for link in machine.links
            )
            if machine.alias is not None:
                assert is_valid_ssh_alias(machine.alias)
                assert (machine.addresses, machine.user, machine.port) == (
                    (),
                    None,
                    None,
                )
                assert (machine.key, machine.export_alias) == (None, False)
                assert ssh.ssh_arguments(machine) == ["--", machine.alias]
                continue
            assert machine.addresses
            assert len(set(machine.addresses)) == len(machine.addresses)
            assert all(is_valid_address(value) for value in machine.addresses)
            assert machine.user is None or is_valid_user(machine.user)
            assert machine.port is None or is_valid_port(machine.port)
            assert machine.key is None or is_valid_key_path(machine.key)
            assert ssh.ssh_arguments(machine) == expected_arguments(
                machine, machine.addresses[0]
            )
            for address in machine.addresses:
                assert ssh.ssh_arguments(machine, address) == expected_arguments(
                    machine, address
                )


@given(machines())
def test_format_reads_back_as_the_same_machines(records: list[Machine]) -> None:
    text = format_machines(records)
    assert parse_machines(text) == records
    assert format_machines(parse_machines(text)) == text


@given(documents(), st.integers(0, 400), TEXT)
def test_loading_fails_only_with_config_error_and_never_shows_a_value(
    text: str, position: int, junk: str
) -> None:
    # A splice that breaks the TOML takes the parser's own error path.
    corrupted = text[:position] + junk + MARKER + text[position:]
    for document in (text, corrupted):
        try:
            parse_machines(document)
        except ConfigError as error:
            assert MARKER not in "".join(traceback.format_exception(error))


@given(documents())
def test_loading_never_changes_the_folder(text: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "machines.toml"
        path.write_text(text, encoding="utf-8")
        before = path.read_bytes(), path.stat().st_mtime_ns
        try:
            load_machines(path)
        except ConfigError:
            pass
        assert sorted(Path(folder).iterdir()) == [path]
        assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@given(st.one_of(URLS, TEXT, st.builds(str.__add__, URLS, TEXT)))
def test_an_accepted_url_is_exact_http_with_a_host(value: str) -> None:
    try:
        accepted = validate_http_url(value)
    except ConfigError:
        return
    assert accepted is value
    assert re.match(r"(?i)https?://", value)
    parts = urlsplit(value)
    assert parts.hostname
    assert "@" not in parts.netloc
    assert not any(
        c.isspace() or c == "\\" or ord(c) < 32 or 127 <= ord(c) <= 159 for c in value
    )


@given(
    st.one_of(
        TEXT,
        ALIASES.map(lambda value: "-" + value),
        st.builds(str.__add__, ALIASES, st.sampled_from(HOSTILE)),
        st.ip_addresses(v=6).map(lambda address: f"{address}%eth0"),
        ADDRESSES,
    )
)
def test_accepted_names_and_addresses_are_one_plain_token(value: str) -> None:
    for predicate in (is_valid_ssh_alias, is_valid_user, is_valid_machine_id):
        if predicate(value):
            assert value[0] != "-"
            assert set(value) <= SAFE
    if is_valid_address(value):
        assert value[0] != "-"
        assert set(value) <= SAFE | {":"}


@given(
    st.sampled_from(["~/", "~\\"]),
    st.text(st.characters(exclude_categories=["Cs"]), max_size=16),
)
def test_a_tilde_key_stays_inside_the_posix_home_folder(prefix: str, rest: str) -> None:
    key = prefix + rest
    if not is_valid_key_path(key):
        return
    with mock.patch.object(Path, "home", return_value=HOME):
        expanded = PurePosixPath(ssh.key_argument(key))
    assert expanded != HOME
    assert expanded.is_relative_to(HOME)
    assert not {".", ".."} & set(expanded.relative_to(HOME).parts)


@given(st.one_of(st.integers(), st.booleans(), st.floats(), TEXT))
def test_only_schema_version_1_or_2_loads(version: object) -> None:
    for collection, number in (("projects", 1), ("machines", 2)):
        text = f"schema_version = {toml(version)}\n{collection} = []\n"
        try:
            parse_machines(text)
        except ConfigError:
            assert not (type(version) is int and version == number)
        else:
            assert type(version) is int and version == number
