"""Machine-file value rules of config.py, settled by enumeration and solvers.

Run from the repository root (one command):

    uv run --locked --with crosshair-tool --with z3-solver \\
        python scripts/proofs/config.py

Prints one line per invariant (PROVED, BOUNDED or REFUTED, the name, the
scope) and exits 1 if any is refuted. Fictional values only; nothing here
reads a file, a key or the SSH configuration.
"""

import ipaddress
import itertools
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from unittest import mock

import z3

from ssh_workbench import ssh
from ssh_workbench.config import (
    ConfigError,
    is_valid_address,
    is_valid_key_path,
    is_valid_machine_id,
    is_valid_port,
    is_valid_ssh_alias,
    is_valid_user,
    parse_machines,
)

UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
LOWER = UPPER.lower()
DIGITS = "0123456789"
SAFE = frozenset(UPPER + LOWER + DIGITS + "._-")
ALL_CODE_POINTS = range(sys.maxunicode + 1)
results: list[tuple[str, str, str]] = []


def report(verdict: str, name: str, scope: str) -> None:
    results.append((verdict, name, scope))
    print(f"{verdict} {name}: {scope}", flush=True)


def strings(alphabet: str, longest: int, prefix: str = "") -> Iterator[str]:
    for length in range(longest + 1):
        for letters in itertools.product(alphabet, repeat=length):
            yield prefix + "".join(letters)


def accepted_characters(predicate: Callable[[object], bool], before: str, after: str):
    """Every code point c for which predicate(before + c + after) holds."""
    return frozenset(
        chr(point)
        for point in ALL_CODE_POINTS
        if predicate(before + chr(point) + after)
    )


# Contracts for CrossHair. Each states what the SSH argument builder relies on.


def port_rule(value: int) -> bool:
    """
    post: __return__ == (1 <= value <= 65535)
    """
    return is_valid_port(value)


def address_safe(value: str) -> bool:
    return value[0] != "-" and all(c in SAFE or c == ":" for c in value)


def address_rule(value: str) -> bool:
    """
    post: (not __return__) or address_safe(value)
    """
    return is_valid_address(value)


def key_rule(value: str) -> bool:
    """
    post: (not __return__) or not value.startswith("-")
    """
    return is_valid_key_path(value)


def crosshair(target: str, seconds: int) -> str:
    """CrossHair's verdict line for one contract function of this file."""
    line = {
        "port_rule": port_rule,
        "address_rule": address_rule,
        "key_rule": key_rule,
    }[target].__code__.co_firstlineno
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "crosshair",
            "check",
            "--report_all",
            "--per_condition_timeout",
            str(seconds),
            f"{__file__}:{line}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    output = (completed.stdout + completed.stderr).strip()
    if completed.returncode == 1:
        return "counterexample: " + output
    if "Confirmed over all paths" in output:
        return "confirmed"
    return "no counterexample" if completed.returncode == 0 else "error: " + output


# Z3 models of the three token regexes, written as the source writes them.


def char_class(letters: str) -> z3.ReRef:
    return z3.Union(*(z3.Re(z3.StringVal(letter)) for letter in letters))


def z3_unsat(*constraints: z3.BoolRef) -> bool:
    solver = z3.Solver()
    solver.add(*constraints)
    return solver.check() == z3.unsat


def z3_accepts(regex: z3.ReRef, value: str) -> bool:
    return z3.is_true(z3.simplify(z3.InRe(z3.StringVal(value), regex)))


def prove_tokens() -> None:
    alnum = UPPER + LOWER + DIGITS
    models = {
        # name: (predicate, first-class, rest-class, Z3 regex as in config.py)
        "alias": (
            is_valid_ssh_alias,
            alnum,
            alnum + "._-",
            z3.Concat(char_class(alnum), z3.Star(char_class(alnum + "._-"))),
        ),
        "user": (
            is_valid_user,
            alnum + "_",
            alnum + "._-",
            z3.Concat(char_class(alnum + "_"), z3.Star(char_class(alnum + "._-"))),
        ),
    }
    id_part = z3.Plus(char_class(LOWER + DIGITS))
    id_regex = z3.Concat(id_part, z3.Star(z3.Concat(z3.Re(z3.StringVal("-")), id_part)))
    failures = []
    for name, (predicate, first, rest, regex) in models.items():
        # The model's classes equal what the real predicate accepts, checked
        # over every code point, first position and later position.
        if accepted_characters(predicate, "", "") != frozenset(first):
            failures.append(f"{name}: first-character class differs")
        if accepted_characters(predicate, "a", "") != frozenset(rest):
            failures.append(f"{name}: later-character class differs")
        # The model and the real predicate agree on every short string over a
        # mixed alphabet, so the regex shape matches too.
        for value in strings("aZ9._-@ ", 4):
            if z3_accepts(regex, value) != predicate(value):
                failures.append(f"{name}: model differs on {value!r}")
                break
        s = z3.String("s")
        safe_star = z3.Star(char_class("".join(sorted(SAFE))))
        if not z3_unsat(z3.InRe(s, regex), z3.PrefixOf(z3.StringVal("-"), s)):
            failures.append(f"{name}: can start with '-'")
        if not z3_unsat(z3.InRe(s, regex), z3.Not(z3.InRe(s, safe_star))):
            failures.append(f"{name}: can hold a character outside [A-Za-z0-9._-]")
        if not z3_unsat(z3.InRe(s, regex), z3.Length(s) == 0):
            failures.append(f"{name}: can be empty")
    if accepted_characters(is_valid_machine_id, "", "") != frozenset(LOWER + DIGITS):
        failures.append("id: first-character class differs")
    if accepted_characters(is_valid_machine_id, "a", "a") != frozenset(
        LOWER + DIGITS + "-"
    ):
        failures.append("id: inner-character class differs")
    for value in strings("az09-_A ", 4):
        if z3_accepts(id_regex, value) != is_valid_machine_id(value):
            failures.append(f"id: model differs on {value!r}")
            break
    s = z3.String("s")
    hyphen = z3.StringVal("-")
    id_safe = z3.Star(char_class(LOWER + DIGITS + "-"))
    for label, bad in [
        ("starts with '-'", z3.PrefixOf(hyphen, s)),
        ("ends with '-'", z3.SuffixOf(hyphen, s)),
        ("holds '--'", z3.Contains(s, z3.StringVal("--"))),
        ("holds a character outside [a-z0-9-]", z3.Not(z3.InRe(s, id_safe))),
        ("is empty", z3.Length(s) == 0),
    ]:
        if not z3_unsat(z3.InRe(s, id_regex), bad):
            failures.append(f"id: {label}")
    if failures:
        report("REFUTED", "token-predicates", "; ".join(failures))
    else:
        report(
            "PROVED",
            "token-predicates",
            "all str values; Z3 on the source regexes, character classes "
            "checked against the real predicates over all 1114112 code points",
        )


def prove_address() -> None:
    failures = []
    # Hostname branch: Z3 on the source regex and its two extra conditions.
    label = z3.Concat(
        char_class(UPPER + LOWER + DIGITS),
        z3.Option(
            z3.Concat(
                z3.Loop(char_class(UPPER + LOWER + DIGITS + "_-"), 0, 61),
                char_class(UPPER + LOWER + DIGITS),
            )
        ),
    )
    host = z3.Concat(label, z3.Star(z3.Concat(z3.Re(z3.StringVal(".")), label)))
    s = z3.String("s")
    branch = z3.And(
        z3.InRe(s, host),
        z3.Length(s) <= 253,
        z3.Not(z3.InRe(s, z3.Plus(char_class(DIGITS + ".")))),
    )
    if not z3_unsat(branch, z3.PrefixOf(z3.StringVal("-"), s)):
        failures.append("hostname can start with '-'")
    safe_star = z3.Star(char_class("".join(sorted(SAFE))))
    if not z3_unsat(branch, z3.Not(z3.InRe(s, safe_star))):
        failures.append("hostname can hold a character outside [A-Za-z0-9._-]")
    # The model's classes against the real predicate, every code point.
    if accepted_characters(is_valid_address, "", "") != frozenset(UPPER + LOWER):
        failures.append("single-character class differs")
    if accepted_characters(is_valid_address, "a", "a") != frozenset(
        UPPER + LOWER + DIGITS + "._-"
    ):
        failures.append("inner-character class differs")
    # Both branches: every short string over an alphabet mixing IP, host and
    # hostile characters.
    alphabet = "0a1fg:.-%@ /[\n_"
    count = 0
    for value in strings(alphabet, 5):
        count += 1
        if is_valid_address(value) and not address_safe(value):
            failures.append(f"accepted {value!r}")
            break
    verdict = crosshair("address_rule", 30)
    if verdict.startswith(("counterexample", "error")):
        failures.append("CrossHair " + verdict)
    if failures:
        report("REFUTED", "address-is-one-safe-token", "; ".join(failures))
    else:
        report(
            "BOUNDED",
            "address-is-one-safe-token",
            "hostname branch proved by Z3; both branches exhaustive over "
            f"{count} strings of length <= 5 over {alphabet!r}; CrossHair "
            f"{verdict} in 30 s",
        )


def prove_digits_and_dots() -> None:
    alphabet = "0256."
    failures = []
    count = 0
    for value in strings(alphabet, 9):
        if not value:
            continue
        count += 1
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            ipv4 = False
        else:
            ipv4 = True
        if is_valid_address(value) != ipv4:
            failures.append(repr(value))
            break
    if failures:
        report("REFUTED", "digits-and-dots-are-ipv4", "accepted " + failures[0])
    else:
        report(
            "BOUNDED",
            "digits-and-dots-are-ipv4",
            f"all {count} nonempty strings of length <= 9 over {alphabet!r}",
        )


def prove_port() -> None:
    failures = []
    verdict = crosshair("port_rule", 30)
    if verdict != "confirmed":
        failures.append("CrossHair " + verdict)
    for port in range(1, 65536):
        text = str(port)
        if not (text[0] in "123456789" and text.isdigit() and len(text) <= 5):
            failures.append(text)
            break
    for value in (True, False, 1.0, 22.0, "22", None, [22]):
        if is_valid_port(value):
            failures.append(repr(value))
    if failures:
        report("REFUTED", "port-is-plain-decimal", "; ".join(failures))
    else:
        report(
            "PROVED",
            "port-is-plain-decimal",
            "every int (CrossHair confirmed over all paths) accepted iff "
            "1..65535; str() of all 65535 accepted values is [1-9][0-9]{0,4}; "
            "bool, float, str, None, list rejected",
        )


def key_literal(value: str) -> bool:
    return (
        value == value.strip()
        and value.isprintable()
        and not any(text in value for text in ('"', "%", "${"))
        and not value.lower().endswith(".pub")
        and (
            value.startswith(("~/", "~\\"))
            or PurePosixPath(value).is_absolute()
            or PureWindowsPath(value).is_absolute()
        )
    )


def prove_key_safety() -> None:
    alphabet = '~/\\a.C:-%"${ \n'
    literal_failures = []
    dashes = []
    count = 0
    for value in strings(alphabet, 5):
        count += 1
        if not is_valid_key_path(value):
            continue
        if not key_literal(value):
            literal_failures.append(repr(value))
        if value.startswith("-"):
            dashes.append(value)
    scope = f"all {count} strings of length <= 5 over {alphabet!r}"
    if literal_failures:
        report("REFUTED", "key-path-is-literal", literal_failures[0] + "; " + scope)
    else:
        report("BOUNDED", "key-path-is-literal", scope)
    verdict = crosshair("key_rule", 30)
    if dashes or verdict.startswith(("counterexample", "error")):
        shortest = min(dashes, key=lambda value: (len(value), value), default="")
        report(
            "REFUTED",
            "key-path-never-starts-with-dash",
            f"{len(dashes)} accepted, shortest {shortest!r}; also '-:/id_x'; "
            f"{scope}; CrossHair {verdict[:80]}",
        )
    else:
        report(
            "BOUNDED",
            "key-path-never-starts-with-dash",
            f"{scope}; CrossHair {verdict} in 30 s",
        )


def home_escapes(home: PurePath, alphabet: str, longest: int) -> tuple[int, list[str]]:
    """Accepted ~ keys whose expanded path is not strictly inside home."""
    escapes = []
    count = 0
    with mock.patch.object(Path, "home", return_value=home):
        for prefix in ("~/", "~\\"):
            for value in strings(alphabet, longest, prefix):
                if not is_valid_key_path(value):
                    continue
                count += 1
                expanded = type(home)(ssh.key_argument(value))
                inside = (
                    expanded != home
                    and expanded.is_relative_to(home)
                    and not {".", ".."} & set(expanded.relative_to(home).parts)
                )
                if not inside:
                    escapes.append(value)
    return count, escapes


def windows_expansion(key: str) -> str:
    with mock.patch.object(
        Path, "home", return_value=PureWindowsPath("C:/Users/fictional")
    ):
        return ssh.key_argument(key)


def prove_key_home() -> None:
    alphabet = "a./\\:D"
    longest = 6
    count, escapes = home_escapes(PurePosixPath("/home/fictional"), alphabet, longest)
    scope = (
        f"all {count} accepted keys '~/'+w or '~\\'+w, w over {alphabet!r}, "
        f"|w| <= {longest}"
    )
    if escapes:
        report("REFUTED", "tilde-key-stays-in-home-posix", f"{escapes[0]!r}; {scope}")
    else:
        report("BOUNDED", "tilde-key-stays-in-home-posix", scope)
    count, escapes = home_escapes(
        PureWindowsPath("C:/Users/fictional"), alphabet, longest
    )
    scope = scope.replace("all", "of", 1)
    if escapes:
        shortest = min(escapes, key=lambda value: (len(value), value))
        report(
            "REFUTED",
            "tilde-key-stays-in-home-windows",
            f"{len(escapes)} escapes, shortest {shortest!r}; '~/.ssh/D:id_x' "
            f"expands to {windows_expansion('~/.ssh/D:id_x')!r}; {scope}",
        )
    else:
        report("BOUNDED", "tilde-key-stays-in-home-windows", scope)


def prove_schema_version() -> None:
    literals = [str(number) for number in range(-65536, 65537)]
    literals += ["true", "false", "1.0", "2.0", "1e0", "+1", "0x1", "0o2", "0b1"]
    literals += ['"1"', '"2"', "'1'", "[]", "[1]", "{}", "1979-05-27", "inf", "nan"]
    literals += ["1_0", "+2", str(2**63), str(-(2**63)), "00", "01"]
    failures = []
    for literal in literals:
        for collection in ("machines", "projects"):
            text = f"schema_version = {literal}\n{collection} = []\n"
            try:
                parse_machines(text)
            except ConfigError:
                accepted = False
            else:
                accepted = True
            expected = (
                literal in ("1", "+1", "0x1", "0b1") and collection == "projects"
            ) or (literal in ("2", "+2", "0o2") and collection == "machines")
            if accepted != expected:
                failures.append(f"{literal} with {collection}")
    if failures:
        report("REFUTED", "schema-version-is-exactly-1-or-2", "; ".join(failures[:3]))
    else:
        report(
            "BOUNDED",
            "schema-version-is-exactly-1-or-2",
            f"{len(literals)} TOML literals (every integer in [-65536, 65536], "
            "bool, float, string, array, table, date, other bases) x 2 collections",
        )


def main() -> int:
    prove_tokens()
    prove_address()
    prove_digits_and_dots()
    prove_port()
    prove_key_safety()
    prove_key_home()
    prove_schema_version()
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
