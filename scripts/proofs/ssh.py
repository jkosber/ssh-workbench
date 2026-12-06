"""Proofs and large enumerations for the native SSH boundary (ssh.py).

Run: uv run --locked --with crosshair-tool --with z3-solver python scripts/proofs/ssh.py

Prints one line per invariant (PROVED, BOUNDED or REFUTED, the name, the
scope), plus a CHECK line showing the OpenSSH reading would notice a missing
`--`, and exits 1 if any is refuted. An optional argument sets the bound of
the single-field enumeration (default 5). Fictional values only; nothing starts a
process and nothing reads an SSH folder.
"""

import importlib.util
import random
import re
import sys
import time
from dataclasses import replace
from pathlib import Path, PurePosixPath, PureWindowsPath

import z3

from ssh_workbench import config, ssh

# Python's own pattern parser, so the model reads each pattern as re does.
_parser = re._parser
c = re._constants

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "test_inv_ssh", ROOT / "tests" / "test_inv_ssh.py"
)
assert SPEC is not None and SPEC.loader is not None
inv = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inv)

refuted = False


def report(verdict: str, name: str, scope: str) -> None:
    global refuted
    refuted = refuted or verdict == "REFUTED"
    print(f"{verdict} {name}: {scope}", flush=True)


# --- Z3: the validators' regular languages -------------------------------


def code_patterns(function) -> list[str]:
    return [
        value
        for value in function.__code__.co_consts
        if isinstance(value, str) and value.startswith("[")
    ]


def to_z3(parsed) -> z3.ReRef:
    items = [node(op, av) for op, av in parsed]
    if not items:
        return z3.Re(z3.StringVal(""))
    return items[0] if len(items) == 1 else z3.Concat(*items)


def node(op, av) -> z3.ReRef:
    """Python's own parse of a pattern, one opcode at a time; anything outside
    this subset stops the proof."""
    if op is c.LITERAL:
        return z3.Re(z3.StringVal(chr(av)))
    if op is c.IN:
        parts = []
        for kind, value in av:
            if kind is c.LITERAL:
                parts.append(z3.Re(z3.StringVal(chr(value))))
            elif kind is c.RANGE:
                parts.append(z3.Range(chr(value[0]), chr(value[1])))
            else:
                raise NotImplementedError(kind)
        return parts[0] if len(parts) == 1 else z3.Union(*parts)
    if op is c.MAX_REPEAT:
        low, high, sub = av
        inner = to_z3(sub)
        if high is c.MAXREPEAT:
            star = z3.Star(inner)
            return star if low == 0 else z3.Concat(z3.Loop(inner, low, low), star)
        return z3.Loop(inner, low, high)
    if op is c.SUBPATTERN:
        return to_z3(av[3])
    if op is c.BRANCH:
        return z3.Union(*(to_z3(branch) for branch in av[1]))
    raise NotImplementedError(op)


def char_class(text: str) -> z3.ReRef:
    return to_z3(_parser.parse(f"[{text}]"))


hostname_pattern = rf"{config._HOST_LABEL}(?:\.{config._HOST_LABEL})*"
# The f-string in is_valid_address joins exactly these pieces.
assert {"(?:\\.", ")*"} <= set(config.is_valid_address.__code__.co_consts)
(alias_pattern,) = code_patterns(config.is_valid_ssh_alias)
(id_pattern,) = code_patterns(config.is_valid_machine_id)
(user_pattern,) = code_patterns(config.is_valid_user)
SAFE = "A-Za-z0-9._-"
LANGUAGES = {
    "machine ID": (id_pattern, "a-z0-9", "a-z0-9-"),
    "SSH alias": (alias_pattern, "A-Za-z0-9_", SAFE),
    "user": (user_pattern, "A-Za-z0-9_", SAFE),
    "hostname": (hostname_pattern, "A-Za-z0-9_", SAFE),
}


def fidelity(pattern: str, regex: z3.ReRef) -> int:
    """The translation agrees with re.fullmatch on sample strings."""
    words = list(inv.words("a0-._@:/ ", 3))
    rng = random.Random(5)
    alphabet = 'aZ09-._@:/ %=~\\"#\t\u00e9'
    words += ["".join(rng.choices(alphabet, k=rng.randint(0, 12))) for _ in range(800)]
    words += ["a" * 61, "a" * 62, "a" * 63, "a" * 64, "-a", "a-", "a--b"]
    for word in words:
        expected = re.fullmatch(pattern, word) is not None
        actual = z3.is_true(z3.simplify(z3.InRe(z3.StringVal(word), regex)))
        assert expected is actual, (pattern, word)
    return len(words)


def prove_languages() -> None:
    for name, (pattern, first, rest) in LANGUAGES.items():
        regex = to_z3(_parser.parse(pattern))
        samples = fidelity(pattern, regex)
        word = z3.String("word")
        shape = z3.Concat(char_class(first), z3.Star(char_class(rest)))
        solver = z3.Solver()
        solver.add(z3.InRe(word, regex), z3.Not(z3.InRe(word, shape)))
        verdict = solver.check()
        if verdict == z3.unsat:
            report(
                "PROVED",
                f"{name} charset",
                f"every str in L(/{pattern}/) is [{first}][{rest}]*, so it never "
                f"starts with '-' (Z3 unsat; translation agreed on {samples} samples)",
            )
        else:
            detail = solver.model() if verdict == z3.sat else verdict
            report("REFUTED", f"{name} charset", f"Z3 {verdict}: {detail}")


# --- Bounded enumerations -------------------------------------------------


def bounded_single_fields(bound: int) -> None:
    start = time.perf_counter()
    count = 0
    with inv.fictional_home():
        for machine, address in inv.single_field_machines(bound):
            inv.check_single_field(machine, address)
            count += 1
    report(
        "BOUNDED",
        "single field never an option",
        f"every str over {inv.ALPHABET!r} up to {bound} letters in each of id, "
        f"user, address, chosen address, key (bare, ~/, /) and alias: {count} "
        f"cases rejected or parsed back ({time.perf_counter() - start:.1f}s)",
    )


def bounded_ports() -> None:
    with inv.fictional_home():
        for port in range(-1000, 70001):
            inv.check_single_field(replace(inv.VALID, port=port), None)
    report(
        "BOUNDED",
        "port never an option",
        "every int port from -1000 to 70000: rejected, or -p str(port) for 1..65535",
    )


class _PosixHome(PurePosixPath):
    @classmethod
    def home(cls) -> PurePosixPath:
        return cls("/home/fictional")


class _WindowsHome(PureWindowsPath):
    @classmethod
    def home(cls) -> PureWindowsPath:
        return cls("C:\\Users\\fictional")


def tilde_failures(flavour, bound: int) -> tuple[int, str | None, str | None]:
    """Valid ~ keys checked, the first that leaves home, the first whose
    parts differ from the key's."""
    original = ssh.Path
    ssh.Path = flavour
    home = flavour.home()
    checked, escape, mismatch = 0, None, None
    try:
        for key in inv.tilde_keys(bound):
            if not config.is_valid_key_path(key):
                continue
            checked += 1
            result = flavour(ssh.key_argument(key))
            parts = (*home.parts, *re.split(r"[\\/]", key[2:]))
            if escape is None and not (result.is_relative_to(home) and result != home):
                escape = f"{key!r} -> {str(result)!r}"
            if mismatch is None and result.parts != parts:
                mismatch = f"{key!r} -> {str(result)!r}"
    finally:
        ssh.Path = original
    return checked, escape, mismatch


def tilde_keys(bound: int) -> None:
    checked, escape, mismatch = tilde_failures(_PosixHome, bound)
    if escape or mismatch:
        report("REFUTED", "tilde key inside home (POSIX)", f"{escape} {mismatch}")
    else:
        report(
            "BOUNDED",
            "tilde key inside home (POSIX)",
            f"every valid ~/ and ~\\ key over {inv.TILDE_ALPHABET!r} up to {bound} "
            f"letters after the tilde ({checked} keys)",
        )
    checked, escape, mismatch = tilde_failures(_WindowsHome, bound)
    if escape or mismatch:
        report(
            "REFUTED",
            "tilde key inside home (Windows)",
            f"first escape {escape}; first changed part {mismatch} "
            f"(of {checked} valid keys over {inv.TILDE_ALPHABET!r} up to {bound})",
        )
    else:
        report("BOUNDED", "tilde key inside home (Windows)", f"{checked} keys")


def model_is_sensitive() -> None:
    """The OpenSSH reading would catch a missing --: without it, a command
    starting with - after the destination is read as options."""
    arguments = ssh.install_arguments(inv.VALID, None, "-oProxyCommand=x")
    without = [argument for argument in arguments if argument != "--"]
    with_dash = inv.openssh_parse(arguments)
    assert with_dash[2] == ["-oProxyCommand=x"]
    assert ("-o", "ProxyCommand=x") in inv.openssh_parse(without)[0]
    report(
        "CHECK",
        "model sanity",
        "the ssh.c reading takes a trailing '-oProxyCommand=x' as the command "
        "with --, and as an option once -- is removed",
    )


def main() -> int:
    bound = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    prove_languages()
    model_is_sensitive()
    bounded_single_fields(bound)
    bounded_ports()
    tilde_keys(6)
    return 1 if refuted else 0


if __name__ == "__main__":
    sys.exit(main())
