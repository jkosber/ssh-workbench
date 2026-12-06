"""Implicit invariants of the native SSH boundary in `ssh_workbench.ssh`.

Each test states, for a whole domain of inputs, something callers and users
rely on: how OpenSSH reads the argument lists, that no machine value becomes
an option, which client binary may run, and how exits and Ctrl+C are read.
Fictional values only; no process starts and no real SSH folder is read.
"""

import getopt
import itertools
import os
import re
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import Mock

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import ConfigError, Machine, validate_machine

# The getopt string in the OpenSSH 10.6p2 `ssh` binary: every letter it takes,
# a colon after each that takes a value.
SSH_OPTSTRING = "1246ACGKMNTVXYZafgknqstvxyB:D:E:F:I:J:L:O:P:Q:R:S:W:b:c:e:i:l:m:o:p:w:"
FICTIONAL_HOME = "/home/fictional"
INVALID_MACHINE = (
    "Invalid machine settings. Check its ID, user, addresses, port and key."
)
INVALID_ALIAS = (
    "Invalid SSH alias. Use ASCII letters/digits, dots, underscores or "
    "hyphens, starting with a letter/digit."
)
KEY_ONLY = {
    "PreferredAuthentications": "publickey",
    "PasswordAuthentication": "no",
    "KbdInteractiveAuthentication": "no",
    "ControlPath": "none",
    "RemoteCommand": "none",
}
# A single config token: OpenSSH splits -o values on whitespace and "=",
# expands % codes and treats # and quotes specially.
TOKEN = re.compile(r"[A-Za-z]+=[A-Za-z0-9._-]+")
SAFE_DESTINATION = re.compile(r"[A-Za-z0-9._:-]+")


def openssh_parse(
    argv: list[str],
) -> tuple[list[tuple[str, str]], str | None, list[str]]:
    """How ssh.c reads its arguments: BSD getopt up to the destination, then,
    unless `--` ended that pass, options again after it. Returns the options,
    the destination and the operands left for the remote command."""
    options: list[tuple[str, str]] = []
    host = None
    terminated = False
    rest = list(argv)
    while True:
        found, after = getopt.getopt(rest, SSH_OPTSTRING)
        consumed = len(rest) - len(after)
        if consumed and rest[consumed - 1] == "--":
            terminated = True
        options += found
        rest = after
        if rest and host is None:
            host, rest = rest[0], rest[1:]
            if rest and not terminated:
                continue
        return options, host, rest


def meaning(options: list[tuple[str, str]]) -> dict[str, str]:
    """The settings the options make; fails on any option given twice."""
    settings: dict[str, str] = {}
    for letter, value in options:
        if letter == "-o":
            assert TOKEN.fullmatch(value), value
            name, setting = value.split("=", 1)
        else:
            name, setting = letter, value
        assert name not in settings, f"{name} given twice"
        settings[name] = setting
    return settings


def connect_meaning(machine: Machine) -> dict[str, str]:
    if machine.alias is not None:
        return {}
    settings = {"HostKeyAlias": machine.id}
    if machine.user is not None:
        settings["-l"] = machine.user
    if machine.port is not None:
        settings["-p"] = str(machine.port)
    if machine.key is not None:
        settings["-i"] = ssh.key_argument(machine.key)
        settings["IdentitiesOnly"] = "yes"
    return settings


@contextmanager
def fictional_home() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "home", lambda: Path(FICTIONAL_HOME))
        yield


# Values chosen to break argument lists: option dashes, destinations with @
# or a URI, separators, % codes, quotes and whitespace.
NASTY = 'a0Z._-@ :/\\%=~"#\t$'
nasty = st.text(alphabet=NASTY, max_size=8) | st.sampled_from(
    ["-oProxyCommand=x", "--", "-", "a@b", "ssh://h", "fe80::1%eth0", "1.2.3", ""]
)
anything = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-3, 70000),
    st.floats(allow_nan=False),
    nasty,
    st.text(max_size=6),
    st.binary(max_size=4),
    st.lists(nasty, max_size=2),
    st.lists(nasty, max_size=2).map(tuple),
)
ALNUM = "abcxyzABCXYZ0189"


def joined(first: str, rest: str, separator: str = "") -> st.SearchStrategy[str]:
    """A cheap stand-in for from_regex: a letter from `first`, then letters
    from `rest`."""
    return st.builds(
        lambda head, tail: head + separator.join(tail),
        st.sampled_from(first),
        st.lists(st.sampled_from(rest), max_size=6),
    )


valid_ids = st.builds(
    "-".join,
    st.lists(st.text("abz019", min_size=1, max_size=3), min_size=1, max_size=3),
)
valid_aliases = joined(ALNUM, ALNUM + "._-")
valid_users = joined(ALNUM + "_", ALNUM + "._-")
hostnames = st.builds(
    ".".join,
    st.lists(
        joined(ALNUM, ALNUM + "_-").filter(lambda label: label[-1] not in "_-"),
        min_size=1,
        max_size=3,
    ),
).filter(lambda name: re.fullmatch(r"[0-9.]+", name) is None)
ids = valid_ids | nasty
aliases = valid_aliases | nasty
users = valid_users | nasty
addresses = st.one_of(hostnames, st.ip_addresses().map(str), nasty)
ports = st.integers(-2, 65537) | st.sampled_from([True, "22", 22.0])
keys = st.one_of(
    st.sampled_from(
        [
            "~/.ssh/id_fictional",
            "~\\.ssh\\id_fictional",
            "/home/fictional/.ssh/id",
            "C:\\Fictional Keys\\id",
            "~/.ssh/id_fictional.pub",
            "~/../x",
            "/",
        ]
    ),
    nasty.map(lambda text: "~/" + text),
    nasty.map(lambda text: "/" + text),
    nasty,
)
direct_machines = st.builds(
    Machine,
    id=ids,
    name=st.just("Fictional"),
    user=st.none() | users,
    addresses=st.lists(addresses, min_size=1, max_size=3).map(tuple),
    port=st.none() | ports,
    key=st.none() | keys,
)
alias_machines = st.builds(
    Machine,
    id=ids,
    name=st.just("Fictional"),
    alias=aliases,
    user=st.none() | st.none() | users,
    port=st.none() | st.none() | ports,
    key=st.none() | st.none() | keys,
)
machines = direct_machines | alias_machines
valid_direct = st.builds(
    Machine,
    id=valid_ids,
    name=st.just("Fictional"),
    user=st.none() | valid_users,
    addresses=st.lists(
        hostnames | st.ip_addresses().map(str), min_size=1, max_size=3, unique=True
    ).map(tuple),
    port=st.none() | st.integers(1, 65535),
    key=st.none() | st.sampled_from(["~/.ssh/id_fictional", "/fictional/id"]),
)
valid_alias = st.builds(
    Machine,
    id=st.just("fictional"),
    name=st.just("Fictional"),
    alias=valid_aliases,
)


commands = st.text(max_size=12) | st.sampled_from(
    ["-oProxyCommand=x", "--", "-v", "exit", "exec sh -c 'true'"]
)


def chosen_address(machine: Machine) -> st.SearchStrategy[str | None]:
    listed = st.sampled_from(machine.addresses) if machine.addresses else st.nothing()
    return st.none() | listed | nasty


@given(machine=valid_direct | valid_alias | machines, data=st.data(), command=commands)
def test_accepted_arguments_parse_back_under_the_openssh_reading(
    machine: Machine, data: st.DataObject, command: str
) -> None:
    """Every list the builders return reads back, under ssh.c's own option
    parsing, as exactly the machine's settings, one destination and the
    intended remote command; a command never becomes an option."""
    address = data.draw(chosen_address(machine))
    with fictional_home():
        try:
            plain = ssh.ssh_arguments(machine, address)
        except ssh.SSHLaunchError:
            return
        install = ssh.install_arguments(machine, address, command)
        login = ssh.login_test_arguments(machine, address)
        settings = connect_meaning(machine)
    if machine.alias is not None:
        destination = machine.alias
    else:
        destination = machine.addresses[0] if address is None else address
        assert destination in machine.addresses

    options, host, operands = openssh_parse(plain)
    assert (meaning(options), host, operands) == (settings, destination, [])
    assert plain[-2:] == ["--", destination]

    options, host, operands = openssh_parse(install)
    unkeyed = {
        name: value
        for name, value in settings.items()
        if name not in ("-i", "IdentitiesOnly")
    }
    expected = {"RemoteCommand": "none", **unkeyed}
    assert (meaning(options), host, operands) == (expected, destination, [command])

    options, host, operands = openssh_parse(login)
    expected = {**KEY_ONLY, **settings}
    assert (meaning(options), host, operands) == (expected, destination, ["exit"])


ALPHABET = "a0-._@:/ %="
BOUND = 3
VALID = Machine("fictional", "Fictional", addresses=("host.example",))


def words(alphabet: str, bound: int) -> Iterator[str]:
    for length in range(bound + 1):
        for letters in itertools.product(alphabet, repeat=length):
            yield "".join(letters)


def single_field_machines(bound: int) -> Iterator[tuple[Machine, str | None]]:
    """Every string up to `bound` letters of ALPHABET in one field, the
    others fixed at fictional valid values."""
    for word in words(ALPHABET, bound):
        yield replace(VALID, id=word), None
        yield replace(VALID, user=word), None
        yield replace(VALID, addresses=(word,)), None
        yield replace(VALID, addresses=("host.example", word)), word
        yield replace(VALID, key=word), None
        yield replace(VALID, key="~/" + word), None
        yield replace(VALID, key="/" + word), None
        yield Machine("fictional", "Fictional", alias=word), None


def check_single_field(machine: Machine, address: str | None) -> None:
    try:
        arguments = ssh.ssh_arguments(machine, address)
    except ssh.SSHLaunchError as error:
        assert str(error) in (INVALID_MACHINE, INVALID_ALIAS)
        return
    options, host, operands = openssh_parse(arguments)
    assert (meaning(options), host, operands) == (
        connect_meaning(machine),
        arguments[-1],
        [],
    )
    assert SAFE_DESTINATION.fullmatch(host), host
    assert not host.startswith("-")


def test_each_field_alone_never_becomes_an_option() -> None:
    """Bounded: no value of any one field, over ALPHABET up to BOUND letters,
    yields a list whose destination is an option, carries @, a URI, % or
    whitespace, or whose settings differ from the machine's."""
    with fictional_home():
        for machine, address in single_field_machines(BOUND):
            check_single_field(machine, address)


@given(
    machine=st.builds(
        Machine,
        id=anything,
        name=st.just("Fictional"),
        alias=anything,
        user=anything,
        addresses=anything,
        port=anything,
        key=anything,
    ),
    address=anything,
)
def test_any_field_values_raise_only_launch_errors(
    machine: Machine, address: object
) -> None:
    """Whatever the types of a machine's fields, the builder returns a list of
    strings or raises SSHLaunchError, the one error Connect and key setup
    catch."""
    with fictional_home():
        try:
            arguments = ssh.ssh_arguments(machine, address)
        except ssh.SSHLaunchError as error:
            assert str(error) in (INVALID_MACHINE, INVALID_ALIAS)
            return
    assert type(arguments) is list
    assert all(type(argument) is str for argument in arguments)


valid_keys = st.sampled_from(
    ["~/.ssh/id_fictional", "~\\keys\\id", "/home/fictional/id", "C:\\Keys\\id"]
)
FIELDS = ("id", "alias", "user", "port", "key", "addresses")
valid_fields = st.fixed_dictionaries(
    {
        "id": valid_ids,
        "alias": valid_aliases,
        "user": valid_users,
        "port": st.integers(1, 65535),
        "key": valid_keys,
        "addresses": st.lists(
            hostnames | st.ip_addresses().map(str), min_size=1, max_size=3, unique=True
        ),
    }
)
# Values of each field's declared type that may break its rule; other types
# are the next test's domain.
invalid_fields = st.fixed_dictionaries(
    {
        "id": nasty,
        "alias": nasty,
        "user": nasty,
        "port": st.integers(-2, 65537) | st.booleans(),
        "key": keys,
        "addresses": st.lists(nasty, min_size=1, max_size=3, unique=True),
    }
)


@given(
    use_alias=st.booleans(),
    optional=st.sets(st.sampled_from(("user", "port", "key"))),
    broken=st.none() | st.sampled_from(FIELDS),
    valid=valid_fields,
    invalid=invalid_fields,
)
def test_launch_accepts_exactly_what_the_loader_accepts(
    use_alias: bool,
    optional: set[str],
    broken: str | None,
    valid: dict[str, object],
    invalid: dict[str, object],
) -> None:
    """The launch recheck and the loader agree on every machine whose fields
    have their declared types and whose addresses are distinct, and a loaded
    machine launches to each of its addresses. Each example breaks at most
    one field, so a check missing from either side shows. An alias machine's
    ID is not rechecked: only the alias reaches its arguments, so the loader
    is asked about the same machine with a valid ID."""
    wanted = {"id", "alias" if use_alias else "addresses"} | (
        set() if use_alias else optional
    )
    if broken is not None:
        wanted.add(broken)
    fields = {name: (invalid if name == broken else valid)[name] for name in wanted}
    entry = {"name": "Fictional", **fields}
    if use_alias:
        entry["id"] = "fictional"
    try:
        loaded = validate_machine(entry, "machines[1]")
    except ConfigError:
        loaded = None
    listed = fields.get("addresses", ())
    machine = Machine(
        fields["id"],
        "Fictional",
        alias=fields.get("alias"),
        user=fields.get("user"),
        addresses=tuple(listed),
        port=fields.get("port"),
        key=fields.get("key"),
    )
    with fictional_home():
        try:
            ssh.ssh_arguments(machine)
        except ssh.SSHLaunchError:
            accepted = False
        else:
            accepted = True
        assert accepted is (loaded is not None)
        if loaded is not None:
            assert loaded == replace(machine, id=entry["id"])
            for address in loaded.addresses:
                assert ssh.ssh_arguments(loaded, address)[-1] == address


def native_name() -> str:
    return "ssh.exe" if sys.platform == "win32" else "ssh"


def test_client_comes_from_the_first_absolute_path_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Bounded: for every PATH of up to three entries drawn from absolute
    folders with and without a client, a folder holding a directory named
    like the client, a relative folder, "." and "", launched from a folder
    with or without its own client, the client that runs is the one in the
    first absolute entry that has one, or none runs."""
    name = native_name()
    first, second, empty, folder = (
        tmp_path / part for part in ("first", "second", "empty", "folder")
    )
    for client in (first / name, second / name):
        client.parent.mkdir()
        client.write_text("fictional client")
        client.chmod(0o755)
    empty.mkdir()
    (folder / name).mkdir(parents=True)
    planted = tmp_path / "planted"
    (planted / "rel").mkdir(parents=True)
    for client in (planted / name, planted / "rel" / name):
        client.write_text("planted client")
        client.chmod(0o755)
    clean = tmp_path / "clean"
    clean.mkdir()
    entries = [str(first), str(second), str(empty), str(folder), "rel", ".", ""]
    clients = {str(first): first / name, str(second): second / name}
    for launch_folder in (planted, clean):
        monkeypatch.chdir(launch_folder)
        for length in range(4):
            for path in itertools.product(entries, repeat=length):
                monkeypatch.setenv("PATH", os.pathsep.join(path))
                expected = next(
                    (clients[entry] for entry in path if entry in clients), None
                )
                if expected is None:
                    with pytest.raises(ssh.SSHLaunchError) as caught:
                        ssh.find_ssh()
                    assert str(caught.value) == (
                        "SSH not found. Install OpenSSH and add it to PATH."
                    )
                else:
                    assert ssh.find_ssh() == str(expected.resolve()), path


def test_interrupted_on_every_posix_status() -> None:
    """Proved over the complete POSIX domain of subprocess return codes, -64
    to 255: only a child killed by SIGINT reads as interrupted; 130 does not."""
    assert [status for status in range(-64, 256) if ssh.interrupted(status)] == [
        -signal.SIGINT
    ]


def _fictional_parent_handler(signum: int, frame: object) -> None:
    raise AssertionError("the parent's handler ran during a handoff")


class _Escape(Exception):
    pass


ESCAPES = [None, KeyboardInterrupt, OSError, ssh.SSHLaunchError, _Escape]


def test_shield_counts_every_ctrl_c_and_restores_through_nesting() -> None:
    """Bounded: for nesting depth 1 to 3, 0 to 2 SIGINTs at each depth, any of
    three prior handlers and any exception leaving the innermost block, each
    SIGINT adds exactly one to the count, none reaches the prior handler or
    raises, and the exact prior handler is back afterwards."""
    original = signal.getsignal(signal.SIGINT)
    priors = [signal.default_int_handler, signal.SIG_IGN, _fictional_parent_handler]
    try:
        for prior in priors:
            for depth in (1, 2, 3):
                for counts in itertools.product((0, 1, 2), repeat=depth):
                    for escape in ESCAPES:
                        signal.signal(signal.SIGINT, prior)
                        before = ssh.ctrl_c_count()
                        _nested(list(counts), escape)
                        assert signal.getsignal(signal.SIGINT) is prior
                        assert ssh.ctrl_c_count() == before + sum(counts)
    finally:
        signal.signal(signal.SIGINT, original)


def _nested(counts: list[int], escape: type[BaseException] | None) -> None:
    def level(remaining: list[int]) -> None:
        outer = signal.getsignal(signal.SIGINT)
        with ssh.ssh_handoff():
            assert signal.getsignal(signal.SIGINT) is ssh._wait_for_ssh
            for _ in range(remaining[0]):
                signal.raise_signal(signal.SIGINT)
            if remaining[1:]:
                level(remaining[1:])
            elif escape is not None:
                raise escape("fictional")
        assert signal.getsignal(signal.SIGINT) is outer

    if escape is None:
        level(counts)
    else:
        with pytest.raises(escape):
            level(counts)


@given(machine=valid_direct | valid_alias, data=st.data(), status=st.integers())
def test_launch_runs_the_resolved_client_without_a_shell_and_returns_its_status(
    machine: Machine, data: st.DataObject, status: int
) -> None:
    """For every valid machine and any integer status, launch_ssh runs the
    absolute client and the builder's list with no shell and the inherited
    terminal, under the shield, returns the status unchanged and restores
    the prior SIGINT handler."""
    address = data.draw(st.none() | st.sampled_from(machine.addresses or (None,)))
    client = Path(FICTIONAL_HOME, "bin", native_name())
    seen: list[object] = []

    def run(arguments: list[str], **options: object) -> subprocess.CompletedProcess:
        seen.append(signal.getsignal(signal.SIGINT))
        return subprocess.CompletedProcess(arguments, status)

    run_mock = Mock(side_effect=run)
    prior = signal.getsignal(signal.SIGINT)
    with fictional_home(), pytest.MonkeyPatch.context() as patch:
        patch.setattr(ssh.shutil, "which", Mock(return_value=str(client)))
        patch.setattr(ssh.subprocess, "run", run_mock)
        assert ssh.launch_ssh(machine, address) == status
        expected = [str(client.resolve()), *ssh.ssh_arguments(machine, address)]
    run_mock.assert_called_once_with(
        expected, shell=False, check=False, stdin=None, stdout=None, stderr=None
    )
    assert seen == [ssh._wait_for_ssh]
    assert signal.getsignal(signal.SIGINT) is prior


class _PosixPath(PurePosixPath):
    @classmethod
    def home(cls) -> _PosixPath:
        return cls(FICTIONAL_HOME)


TILDE_ALPHABET = "a./\\:CD"


def tilde_keys(bound: int) -> Iterator[str]:
    for word in words(TILDE_ALPHABET, bound):
        yield "~/" + word
        yield "~\\" + word


def test_tilde_key_expands_inside_home_on_posix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded: every key the rules accept that starts with ~/ or ~\\, over
    TILDE_ALPHABET up to 4 letters after the tilde, names a file strictly
    inside the home folder, one path part per part of the key, when
    Path has POSIX semantics."""
    from ssh_workbench.config import is_valid_key_path

    monkeypatch.setattr(ssh, "Path", _PosixPath)
    home = _PosixPath.home()
    checked = 0
    for key in tilde_keys(4):
        if not is_valid_key_path(key):
            continue
        parts = re.split(r"[\\/]", key[2:])
        result = _PosixPath(ssh.key_argument(key))
        assert result.parts == (*home.parts, *parts), key
        assert result.is_relative_to(home) and result != home
        checked += 1
    assert checked > 1000
