"""Implicit invariants of status.py: what reaches `ssh -G` and the socket layer.

Every process and socket boundary is substituted. The port checks run the real
`socket.create_connection` with a lookup limited to numeric addresses, so no
name reaches a resolver, and with `connect` replaced by a recorder, so nothing
leaves the machine.
"""

import re
import socket
import subprocess
import tempfile
from collections.abc import Callable
from itertools import product
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import status
from ssh_workbench.config import Machine, is_valid_ssh_alias
from ssh_workbench.ssh import SSHLaunchError
from ssh_workbench.status import (
    AliasTarget,
    MachineStatus,
    State,
    check_machine,
    port_open,
    resolve_alias,
)

pytestmark = pytest.mark.usefixtures("no_external_actions")

# Taken at import, before no_external_actions replaces both with failures.
REAL_CREATE_CONNECTION = socket.create_connection
REAL_GETADDRINFO = socket.getaddrinfo

ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
ALIAS_CHARACTERS = frozenset(ALNUM + "._-")
FAKE_SSH = "fictional-bin/ssh"
G_OUTPUT = "hostname 192.0.2.40\nport 2222\n"
# The characters str.splitlines breaks on; a value drawn without them stays on
# its own line of ssh -G output.
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"


def alias_spec(value: str) -> bool:
    """One argument that no tool can read as an option, a destination or two words."""
    return (
        bool(value) and value[0] in ALNUM and all(c in ALIAS_CHARACTERS for c in value)
    )


aliases = st.one_of(
    st.text(),
    st.text(alphabet=sorted(ALIAS_CHARACTERS | set(" @%=:/\n\x00é٣")), max_size=12),
    st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]*", fullmatch=True),
)


@given(aliases)
def test_the_alias_rule_accepts_one_safe_token(alias: str) -> None:
    assert is_valid_ssh_alias(alias) is alias_spec(alias)


class Finished:
    """A Popen stand-in for an ssh -G that has already exited."""

    def __init__(self, outcome: subprocess.CompletedProcess[str]) -> None:
        self.args = outcome.args
        self.returncode = outcome.returncode
        self.output = outcome.stdout
        self.timeouts: list[float | None] = []

    def __enter__(self) -> Finished:
        return self

    def __exit__(self, *details: object) -> None:
        pass

    def communicate(
        self, input: str | None = None, timeout: float | None = None
    ) -> tuple[str, None]:
        self.timeouts.append(timeout)
        return self.output, None

    def poll(self) -> int:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode


class FakePopen:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls: list[tuple[list[str], dict[str, object]]] = []
        self.timeouts: list[float | None] = []

    def __call__(self, arguments: list[str], **options: object) -> object:
        self.calls.append((list(arguments), options))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        assert isinstance(self.outcome, subprocess.CompletedProcess)
        process = Finished(self.outcome)
        process.timeouts = self.timeouts
        return process


def run_resolve(
    alias: str, outcome: object, folder: str | None = None
) -> tuple[AliasTarget | None, FakePopen]:
    run = FakePopen(outcome)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(status, "find_ssh", lambda: FAKE_SSH)
        patch.setattr(status.subprocess, "Popen", run)
        if folder is None:
            patch.delenv("SSH_WORKBENCH_SSH_DIR", raising=False)
        else:
            patch.setenv("SSH_WORKBENCH_SSH_DIR", folder)
        return resolve_alias(alias), run


def completed(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


ABSOLUTE_FOLDER = str(Path(tempfile.gettempdir()) / "fictional-ssh")


@given(aliases, st.sampled_from([None, "", "relative-ssh", ABSOLUTE_FOLDER]))
def test_ssh_g_starts_only_for_a_valid_alias_with_fixed_arguments(
    alias: str, folder: str | None
) -> None:
    result, run = run_resolve(alias, completed(G_OUTPUT), folder)

    if not is_valid_ssh_alias(alias):
        assert (result, run.calls) == (None, [])
        return
    assert result == AliasTarget("192.0.2.40", 2222, proxied=False)
    [(arguments, options)] = run.calls
    config = [] if folder != ABSOLUTE_FOLDER else ["-F", str(Path(folder) / "config")]
    assert arguments == [FAKE_SSH, "-G", *config, "--", alias]
    # The alias is the only argument after --, and nothing before it is user data.
    assert arguments.index("--") == len(arguments) - 2
    assert options["shell"] is False
    assert options["stdin"] is subprocess.DEVNULL
    assert options["stdout"] is subprocess.PIPE
    assert options["stderr"] is subprocess.DEVNULL
    assert run.timeouts == [10.0]


@given(st.integers(min_value=-(2**31), max_value=2**31), st.text())
def test_any_ssh_g_output_parses_to_a_target_or_none(
    returncode: int, stdout: str
) -> None:
    result, _ = run_resolve("lab-host", completed(stdout, returncode))

    assert result is None or type(result) is AliasTarget
    if returncode != 0:
        assert result is None


def exception_classes(*roots: type[BaseException]) -> list[type[BaseException]]:
    found: list[type[BaseException]] = []
    pending = list(roots)
    while pending:
        cls = pending.pop()
        if cls not in found:
            found.append(cls)
            pending.extend(cls.__subclasses__())
    return found


def instance(cls: type[BaseException]) -> BaseException:
    return cls.__new__(cls)


def test_every_launch_failure_is_none() -> None:
    classes = exception_classes(SSHLaunchError, OSError, subprocess.SubprocessError)
    assert subprocess.TimeoutExpired in classes
    assert ConnectionRefusedError in classes
    for cls in classes:
        result, run = run_resolve("lab-host", instance(cls))
        assert result is None, cls
        assert len(run.calls) == 1, cls

        def missing(error: BaseException = instance(cls)) -> str:
            raise error

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(status, "find_ssh", missing)
            patch.setattr(status.subprocess, "Popen", FakePopen(AssertionError()))
            assert resolve_alias("lab-host") is None, cls


KEYS = (
    "hostname",
    "HostName",
    "HOSTNAME",
    "port",
    "Port",
    "user",
    "User",
    "proxyjump",
    "ProxyJump",
    "proxycommand",
    "ProxyCommand",
    "identityfile",
    "IdentityFile",
    "identitiesonly",
    "IdentitiesOnly",
    "gatewayports",
    "",
)
values = st.one_of(
    st.text(st.characters(exclude_characters=LINE_BREAKS)),
    st.sampled_from(["none", "None", "NONE", "yes", "Yes", "no", " 22 ", "0"]),
    st.from_regex(r" ?[0-9]{1,7} ?", fullmatch=True),
    st.from_regex(r"[0-9]{1,5}", fullmatch=True).map(
        lambda digits: digits.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
    ),
)
lines = st.lists(st.tuples(st.sampled_from(KEYS), values), max_size=12)


@given(lines)
def test_a_parsed_target_follows_the_first_line_of_each_key(
    pairs: list[tuple[str, str]],
) -> None:
    stdout = "".join(f"{key} {value}\n" for key, value in pairs)
    first: dict[str, str] = {}
    for key, value in pairs:
        first.setdefault(key.lower(), value.strip())

    result, _ = run_resolve("lab-host", completed(stdout))

    host, port = first.get("hostname", ""), first.get("port", "")
    if not host or re.fullmatch(r"[0-9]{1,5}", port, re.ASCII) is None:
        assert result is None
        return
    assert result == AliasTarget(
        host,
        int(port),
        proxied=any(
            first.get(key, "none").lower() != "none"
            for key in ("proxyjump", "proxycommand")
        ),
        user=first.get("user", ""),
        identity_files=tuple(
            value.strip() for key, value in pairs if key.lower() == "identityfile"
        ),
        identities_only=first.get("identitiesonly", "no").lower() == "yes",
    )
    # What reaches the socket layer: one stripped line, a port of ASCII digits.
    assert host == host.strip() and len(host.splitlines()) == 1
    assert 0 <= result.port <= 99999


ADDRESSES = (
    "192.0.2.1",
    "2001:db8::7",
    "lab.example.test",
    "198.51.100.7",
    "box.example",
)


def recorder(answering: set[str]) -> tuple[Callable[[str, int], bool], list]:
    calls: list[tuple[str, int]] = []

    def reachable(host: str, port: int) -> bool:
        calls.append((host, port))
        return host in answering

    return reachable, calls


def test_a_direct_machine_probes_its_addresses_in_order_until_one_answers() -> None:
    for count, port in product(range(len(ADDRESSES) + 1), (None, 1, 22, 2222, 65535)):
        addresses = ADDRESSES[:count]
        machine = Machine("box", "Box", addresses=addresses, port=port)
        for pattern in product((False, True), repeat=count):
            answering = {a for a, up in zip(addresses, pattern, strict=True) if up}
            reachable, calls = recorder(answering)

            result = check_machine(machine, None, reachable)

            probed = port or 22
            if answering:
                first = next(a for a in addresses if a in answering)
                expected = MachineStatus(State.ONLINE, address=first)
                stop = addresses.index(first) + 1
            else:
                expected, stop = MachineStatus(State.OFFLINE), count
            assert result == expected
            assert calls == [(a, probed) for a in addresses[:stop]]


def test_an_alias_machine_probes_only_its_unproxied_target() -> None:
    machines = (
        Machine("lab", "Lab", alias="lab-host"),
        # Addresses or a port beside an alias are never probed.
        Machine("lab", "Lab", alias="lab-host", addresses=ADDRESSES, port=2222),
    )
    targets: list[AliasTarget | None] = [None]
    for host, port, proxied in product(ADDRESSES, (1, 22, 65535), (False, True)):
        targets.append(AliasTarget(host, port, proxied))
    for machine, target, up in product(machines, targets, (False, True)):
        answering = set(ADDRESSES) if up else set()
        reachable, calls = recorder(answering)

        result = check_machine(machine, target, reachable)

        if target is None:
            assert result == MachineStatus(
                State.UNKNOWN, reason="SSH could not resolve the alias"
            )
            assert calls == []
        elif target.proxied:
            assert result == MachineStatus(
                State.UNKNOWN, reason="the alias uses ProxyJump or ProxyCommand"
            )
            assert calls == []
        else:
            assert result == MachineStatus(State.ONLINE if up else State.OFFLINE)
            assert calls == [(target.host, target.port)]


class Wire:
    """The socket layer under the real create_connection, with no resolver or wire."""

    def __init__(self, accept: list[bool]) -> None:
        self.accept = accept
        self.lookups: list[tuple[object, object]] = []
        self.connects: list[tuple[socket.socket, tuple]] = []
        self.timeouts: list[object] = []
        self.sent: list[str] = []

    def install(self, patch: pytest.MonkeyPatch) -> None:
        wire = self
        real_settimeout = socket.socket.settimeout

        def numeric_only(host, port, family=0, socktype=0, proto=0, flags=0):
            wire.lookups.append((host, port))
            return REAL_GETADDRINFO(
                host, port, family, socktype, proto, flags | socket.AI_NUMERICHOST
            )

        def connect(sock: socket.socket, address: tuple) -> None:
            wire.connects.append((sock, address))
            if not (wire.accept.pop(0) if wire.accept else False):
                raise ConnectionRefusedError()

        def settimeout(sock: socket.socket, value: object) -> None:
            wire.timeouts.append(value)
            real_settimeout(sock, value)

        def send(name: str):
            def unexpected(sock: socket.socket, *args: object) -> None:
                wire.sent.append(name)
                raise AssertionError(f"port_open called {name}")

            return unexpected

        patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
        patch.setattr(socket, "getaddrinfo", numeric_only)
        patch.setattr(socket.socket, "connect", connect)
        patch.setattr(socket.socket, "connect_ex", connect)
        patch.setattr(socket.socket, "settimeout", settimeout)
        # sendmsg exists only on Unix.
        for name in ("send", "sendall", "sendto", "sendmsg"):
            if hasattr(socket.socket, name):
                patch.setattr(socket.socket, name, send(name))


hosts = st.one_of(st.ip_addresses().map(str), st.text())


@given(hosts, st.integers(min_value=1, max_value=65535), st.lists(st.booleans()))
def test_a_port_check_probes_only_the_requested_port_and_sends_nothing(
    host: str, port: int, accept: list[bool]
) -> None:
    wire = Wire(list(accept))
    with pytest.MonkeyPatch.context() as patch:
        wire.install(patch)
        result = port_open(host, port)

    assert type(result) is bool
    assert wire.lookups == [(host, port)]
    assert all(address[1] == port for _, address in wire.connects)
    assert set(wire.timeouts) <= {3.0}
    assert wire.sent == []
    # True exactly when a connection opened; every socket is closed again.
    accepted = accept[: len(wire.connects)]
    assert result is any(accepted)
    assert all(sock.fileno() == -1 for sock, _ in wire.connects)


def test_every_os_or_unicode_error_from_the_connection_is_offline() -> None:
    classes = exception_classes(OSError, UnicodeError)
    assert socket.gaierror in classes and UnicodeEncodeError in classes
    for cls in classes:
        with pytest.MonkeyPatch.context() as patch:
            error = instance(cls)

            def failing(*args: object, **kwargs: object) -> socket.socket:
                raise error

            patch.setattr(status.socket, "create_connection", failing)
            assert port_open("192.0.2.1", 22) is False, cls
