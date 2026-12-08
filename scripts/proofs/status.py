"""Proofs for the implicit invariants of status.py.

Run from the repository root:

    uv run --locked --with crosshair-tool --with z3-solver \\
        python scripts/proofs/status.py

One line per invariant: PROVED, BOUNDED or REFUTED, the name and the scope.
Exits 1 if any invariant is refuted. Every process and socket boundary is
substituted: no SSH runs, no name reaches a resolver and nothing is sent.
"""

import itertools
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import z3

from ssh_workbench import status
from ssh_workbench.config import Machine, is_valid_ssh_alias
from ssh_workbench.status import AliasTarget, MachineStatus, State, check_machine

ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
ALIAS_CHARACTERS = ALNUM + "._-"
FAKE_SSH = "fictional-bin/ssh"
ABSOLUTE_FOLDER = str(Path(tempfile.gettempdir()) / "fictional-ssh")
VERDICTS: list[str] = []


def report(verdict: str, name: str, scope: str) -> None:
    VERDICTS.append(verdict)
    print(f"{verdict} {name}: {scope}", flush=True)


def alias_language() -> z3.ReRef:
    """The z3 model of config.is_valid_ssh_alias: [A-Za-z0-9][A-Za-z0-9._-]*."""
    alnum = z3.Union(z3.Range("A", "Z"), z3.Range("a", "z"), z3.Range("0", "9"))
    rest = z3.Union(alnum, z3.Re("."), z3.Re("_"), z3.Re("-"))
    return z3.Concat(alnum, z3.Star(rest))


def alias_is_one_safe_token() -> None:
    language = alias_language()
    # The model agrees with the code on every string up to length 3 over an
    # alphabet with each class of character the rule must accept or reject.
    alphabet = "aZ0._- @=\n%\u00e9\u0663/\x00"
    checked = 0
    for length in range(4):
        for letters in itertools.product(alphabet, repeat=length):
            value = "".join(letters)
            model = z3.is_true(z3.simplify(z3.InRe(z3.StringVal(value), language)))
            if model != is_valid_ssh_alias(value):
                raise SystemExit(f"the z3 model differs from the code on {value!r}")
            checked += 1
    value, index = z3.String("value"), z3.Int("index")
    allowed = z3.Union(*(z3.Re(c) for c in ALIAS_CHARACTERS))
    outside = z3.And(
        0 <= index,
        index < z3.Length(value),
        z3.Not(z3.InRe(z3.SubString(value, index, 1), allowed)),
    )
    solver = z3.Solver()
    solver.add(z3.InRe(value, language))
    solver.add(
        z3.Or(
            z3.Length(value) == 0,
            z3.PrefixOf(z3.StringVal("-"), value),
            outside,
        )
    )
    verdict = solver.check()
    if verdict == z3.unsat:
        report(
            "PROVED",
            "alias-is-one-safe-token",
            "every string z3's Unicode alphabet allows; model checked against"
            f" re.fullmatch on {checked} strings",
        )
    elif verdict == z3.sat:
        report("REFUTED", "alias-is-one-safe-token", repr(solver.model()[value]))
    else:
        raise SystemExit(f"z3 returned {verdict}")


class FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def __call__(self, arguments: list[str], **options: object) -> object:
        self.calls.append((list(arguments), options))
        return subprocess.CompletedProcess([], 0, "hostname 192.0.2.40\nport 22\n")


def ssh_g_only_for_a_valid_alias() -> None:
    alphabet = "aZ09._- @=\n\u00e9\u0663"
    folders = (None, "relative-ssh", ABSOLUTE_FOLDER)
    saved_run, saved_find = subprocess.run, status.find_ssh
    saved_folder = os.environ.get("SSH_WORKBENCH_SSH_DIR")
    failures: list[str] = []
    checked = 0
    try:
        status.find_ssh = lambda: FAKE_SSH
        for folder in folders:
            if folder is None:
                os.environ.pop("SSH_WORKBENCH_SSH_DIR", None)
            else:
                os.environ["SSH_WORKBENCH_SSH_DIR"] = folder
            config = (
                ["-F", str(Path(ABSOLUTE_FOLDER) / "config")]
                if folder == ABSOLUTE_FOLDER
                else []
            )
            for length in range(5):
                for letters in itertools.product(alphabet, repeat=length):
                    alias = "".join(letters)
                    run = FakeRun()
                    status.subprocess.run = run
                    result = status.resolve_alias(alias)
                    checked += 1
                    if not is_valid_ssh_alias(alias):
                        if result is not None or run.calls:
                            failures.append(repr(alias))
                        continue
                    expected = [FAKE_SSH, "-G", *config, "--", alias]
                    [(arguments, options)] = run.calls
                    if (
                        arguments != expected
                        or options.get("shell") is not False
                        or options.get("stdin") is not subprocess.DEVNULL
                        or options.get("stderr") is not subprocess.DEVNULL
                        or result != AliasTarget("192.0.2.40", 22, False)
                    ):
                        failures.append(repr(alias))
    finally:
        subprocess.run, status.find_ssh = saved_run, saved_find
        if saved_folder is None:
            os.environ.pop("SSH_WORKBENCH_SSH_DIR", None)
        else:
            os.environ["SSH_WORKBENCH_SSH_DIR"] = saved_folder
    scope = (
        f"{checked} calls: every string up to length 4 over {len(alphabet)}"
        " characters, SSH folder unset, relative and absolute"
    )
    if failures:
        report("REFUTED", "ssh-g-only-for-a-valid-alias", ", ".join(failures[:5]))
    else:
        report("BOUNDED", "ssh-g-only-for-a-valid-alias", scope)


ADDRESSES = (
    "192.0.2.1",
    "2001:db8::7",
    "lab.example.test",
    "198.51.100.7",
    "box.example",
    "203.0.113.9",
    "fd00::22",
    "garden.example.test",
)


def check_machine_outcomes() -> None:
    failures: list[str] = []
    checked = 0
    for count, port in itertools.product(
        range(len(ADDRESSES) + 1), (None, 1, 22, 2222, 65535)
    ):
        addresses = ADDRESSES[:count]
        machine = Machine("box", "Box", addresses=addresses, port=port)
        for pattern in itertools.product((False, True), repeat=count):
            answering = {a for a, up in zip(addresses, pattern, strict=True) if up}
            calls: list[tuple[str, int]] = []

            def reachable(host: str, probe: int) -> bool:
                calls.append((host, probe))
                return host in answering

            result = check_machine(machine, None, reachable)
            checked += 1
            first = next((a for a in addresses if a in answering), None)
            stop = count if first is None else addresses.index(first) + 1
            expected = (
                MachineStatus(State.OFFLINE)
                if first is None
                else MachineStatus(State.ONLINE, address=first)
            )
            if result != expected or calls != [
                (a, port or 22) for a in addresses[:stop]
            ]:
                failures.append(f"{addresses} {port} {pattern}")
    targets: list[AliasTarget | None] = [None]
    targets += [
        AliasTarget(host, port, proxied)
        for host, port, proxied in itertools.product(
            ADDRESSES, (1, 22, 65535), (False, True)
        )
    ]
    for target, up in itertools.product(targets, (False, True)):
        calls = []

        def reachable(host: str, probe: int) -> bool:
            calls.append((host, probe))
            return up

        machine = Machine("lab", "Lab", alias="lab-host", addresses=ADDRESSES)
        result = check_machine(machine, target, reachable)
        checked += 1
        if target is None:
            good = calls == [] and result.state is State.UNKNOWN
        elif target.proxied:
            good = calls == [] and result.state is State.UNKNOWN
        else:
            good = calls == [(target.host, target.port)] and result == MachineStatus(
                State.ONLINE if up else State.OFFLINE
            )
        if not good:
            failures.append(f"{target} {up}")
    scope = (
        f"{checked} cases: 0 to {len(ADDRESSES)} addresses, 5 ports, every"
        " answer pattern; no target, proxied and direct alias targets"
    )
    if failures:
        report("REFUTED", "check-machine-outcomes", "; ".join(failures[:3]))
    else:
        report("BOUNDED", "check-machine-outcomes", scope)


def direct_contract(
    addresses: tuple[str, ...], port: int, answering: frozenset[str]
) -> State:
    """CrossHair's target: a direct machine's check over symbolic inputs.

    pre: 1 <= port <= 65535
    post: __return__ in (State.ONLINE, State.OFFLINE)
    post: (__return__ == State.ONLINE) == any(a in answering for a in addresses)
    """
    calls: list[tuple[str, int]] = []

    def reachable(host: str, probe: int) -> bool:
        calls.append((host, probe))
        return host in answering

    machine = Machine("box", "Box", addresses=addresses, port=port)
    result = check_machine(machine, None, reachable)
    assert all(probe == port for _, probe in calls)
    assert [host for host, _ in calls] == list(addresses[: len(calls)])
    if result.state is State.ONLINE:
        assert result.address == calls[-1][0] and result.address in answering
        assert not any(host in answering for host, _ in calls[:-1])
    else:
        assert len(calls) == len(addresses)
    return result.state


def check_machine_crosshair() -> None:
    seconds = 30
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "crosshair",
            "check",
            "--report_all",
            "--analysis_kind=PEP316",
            f"--per_condition_timeout={seconds}",
            f"{Path(__file__).resolve()}",
        ],
        shell=False,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    lines = [line for line in completed.stdout.splitlines() if ": " in line]
    if completed.returncode == 1:
        report("REFUTED", "check-machine-crosshair", lines[0] if lines else "")
    elif completed.returncode != 0 or not lines:
        raise SystemExit(f"crosshair failed: {completed.stdout}{completed.stderr}")
    elif all("Confirmed over all paths" in line for line in lines):
        report("PROVED", "check-machine-crosshair", "CrossHair, every path")
    else:
        report(
            "BOUNDED",
            "check-machine-crosshair",
            f"CrossHair found no counterexample in {seconds} s per condition"
            " (direct machines, symbolic addresses, port 1..65535, answers)",
        )


def port_check_probes_the_requested_port() -> None:
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect
    connects: list[tuple[socket.socket, tuple]] = []

    def numeric_only(host, port, family=0, socktype=0, proto=0, flags=0):
        return real_getaddrinfo(
            host, port, family, socktype, proto, flags | socket.AI_NUMERICHOST
        )

    def refuse(sock: socket.socket, address: tuple) -> None:
        connects.append((sock, address))
        raise ConnectionRefusedError()

    failures: list[str] = []
    checked = 0
    try:
        socket.getaddrinfo = numeric_only
        socket.socket.connect = refuse
        for host in ("192.0.2.1", "2001:db8::7"):
            for port in range(1, 65536):
                connects.clear()
                result = status.port_open(host, port)
                checked += 1
                if (
                    result is not False
                    or len(connects) != 1
                    or connects[0][1][1] != port
                    or connects[0][0].fileno() != -1
                ):
                    failures.append(f"{host} {port}")
    finally:
        socket.getaddrinfo, socket.socket.connect = real_getaddrinfo, real_connect
    if failures:
        report("REFUTED", "port-check-probes-the-requested-port", failures[0])
    else:
        report(
            "BOUNDED",
            "port-check-probes-the-requested-port",
            f"{checked} checks: every port 1..65535 for one IPv4 and one IPv6"
            " numeric host, one connect each, socket closed",
        )


def main() -> int:
    alias_is_one_safe_token()
    ssh_g_only_for_a_valid_alias()
    check_machine_outcomes()
    port_check_probes_the_requested_port()
    check_machine_crosshair()
    return 1 if "REFUTED" in VERDICTS else 0


if __name__ == "__main__":
    sys.exit(main())
