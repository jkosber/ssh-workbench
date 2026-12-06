"""Proofs for the invariants of ssh_workbench.keys; fictional keys only.

Run: uv run --locked --with crosshair-tool --with z3-solver python
scripts/proofs/keys.py

One line per invariant: PROVED, BOUNDED or REFUTED, its name and its scope.
Exits 1 if any is refuted. Nothing here reads a real key or runs SSH.
"""

import base64
import itertools
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import z3

from ssh_workbench import keys
from ssh_workbench.config import is_valid_machine_id
from ssh_workbench.keys import (
    _BASE64,
    _COMMENT,
    _WINDOWS_SCRIPT,
    KEY_TYPES,
    KeySetupError,
    PublicKey,
    keygen_arguments,
    new_key_path,
    parse_public_key,
    posix_install_command,
)

# The character classes of the two regexes, as code point ranges. The Z3
# model and the exhaustive check below are both built from these lists.
COMMENT_RANGES = [(65, 90), (97, 122), (48, 57), (46, 46), (95, 95), (64, 64)]
COMMENT_RANGES += [(43, 43), (45, 45)]
BASE64_RANGES = [(65, 90), (97, 122), (48, 57), (43, 43), (47, 47)]
# Every character a parsed key line can hold: the classes, "=" and a space.
SAFE = "".join(
    chr(c) for lo, hi in COMMENT_RANGES + BASE64_RANGES for c in range(lo, hi + 1)
)
SAFE = "".join(sorted(set(SAFE + "= ")))
# What a shell or PowerShell could read in quoted text: quotes, PowerShell's
# typographic single quotes, expansions, escapes, history and line breaks.
SPECIAL = "'\"$\x60\\!\n\r‘’‚‛%^&|<>;()*?[]{}~#\t"

results: list[tuple[str, str, str]] = []


def report(verdict: str, name: str, scope: str) -> None:
    results.append((verdict, name, scope))
    print(f"{verdict} {name}: {scope}", flush=True)


def blob(key_type: str, payload: bytes = b"\x01" * 32) -> str:
    data = struct.pack(">I", len(key_type)) + key_type.encode()
    data += struct.pack(">I", len(payload)) + payload
    return base64.b64encode(data).decode()


def char_class(ranges: list[tuple[int, int]]) -> z3.ReRef:
    return z3.Union(*(z3.Range(chr(lo), chr(hi)) for lo, hi in ranges))


def z3_unsat(*claims: z3.BoolRef) -> bool:
    solver = z3.Solver()
    solver.set("timeout", 120_000)
    solver.add(*claims)
    return solver.check() == z3.unsat


# The model: _COMMENT is [C]+(?: [C]+)*, _BASE64 is [B]+={0,2}, and a parsed
# line is TYPE " " BLOB, then " " COMMENT when a comment was kept
# (PublicKey.line joins the non-empty parts with one space).
COMMENT_RE = z3.Concat(
    z3.Plus(char_class(COMMENT_RANGES)),
    z3.Star(z3.Concat(z3.Re(" "), z3.Plus(char_class(COMMENT_RANGES)))),
)
BASE64_RE = z3.Concat(z3.Plus(char_class(BASE64_RANGES)), z3.Loop(z3.Re("="), 0, 2))
TYPE_RE = z3.Union(*(z3.Re(t) for t in sorted(KEY_TYPES)))


def model_matches_python() -> bool:
    """Each class equals its regex on every code point, and SAFE avoids SPECIAL."""
    comment = {chr(c) for lo, hi in COMMENT_RANGES for c in range(lo, hi + 1)}
    base = {chr(c) for lo, hi in BASE64_RANGES for c in range(lo, hi + 1)}
    for code in range(0x110000):
        char = chr(code)
        if (_COMMENT.fullmatch(char) is not None) != (char in comment):
            return False
        if (_BASE64.fullmatch(char) is not None) != (char in base):
            return False
    # The structure: a space joins comment words; "=" only pads base64.
    structure = (
        _COMMENT.pattern == "[A-Za-z0-9._@+-]+(?: [A-Za-z0-9._@+-]+)*"
        and _BASE64.pattern == "[A-Za-z0-9+/]+={0,2}"
    )
    return structure and not set(SAFE) & set(SPECIAL)


def comment_insertion_exhaustive() -> bool:
    """parse_public_key on "<type> <blob> a<c>b" for every code point c."""
    head = f"ssh-ed25519 {blob('ssh-ed25519')} "
    for code in range(0x110000):
        char = chr(code)
        key = parse_public_key(f"{head}a{char}b")
        if code < 32 or code == 127:
            expected = None
        elif char in SAFE and char not in "=/":
            expected = PublicKey("ssh-ed25519", blob("ssh-ed25519"), f"a{char}b")
        else:
            expected = PublicKey("ssh-ed25519", blob("ssh-ed25519"), None)
        if key != expected:
            print(f"  mismatch at U+{code:04X}: {key!r}", flush=True)
            return False
    return True


def line_charset() -> None:
    line, key_type, data, comment = z3.Strings("line type blob comment")
    tail = z3.Or(comment == z3.StringVal(""), z3.InRe(comment, COMMENT_RE))
    joined = z3.If(
        comment == z3.StringVal(""),
        z3.Concat(key_type, z3.StringVal(" "), data),
        z3.Concat(key_type, z3.StringVal(" "), data, z3.StringVal(" "), comment),
    )
    safe = z3.Star(z3.Union(*(z3.Re(c) for c in SAFE)))
    ok = (
        model_matches_python()
        and comment_insertion_exhaustive()
        and z3_unsat(
            z3.InRe(key_type, TYPE_RE),
            z3.InRe(data, BASE64_RE),
            tail,
            line == joined,
            z3.Not(z3.InRe(line, safe)),
        )
    )
    report(
        "PROVED" if ok else "REFUTED",
        "parsed-line-charset",
        "every line of the modeled language (all lengths) is over "
        "[A-Za-z0-9+/=._@- ]; classes checked on all 0x110000 code points",
    )


def posix_command_quoting() -> None:
    sample = PublicKey("ssh-ed25519", blob("ssh-ed25519"), "dev@box")
    other = PublicKey("ssh-rsa", blob("ssh-rsa", b"\x02" * 7), None)
    parts = []
    for key in (sample, other):
        command = posix_install_command(key)
        before, after = command.split(key.line)
        prefix, middle = before.split(key.blob)
        parts.append((prefix, middle, after))
    prefix, middle, after = parts[0]
    fixed = (
        parts[0] == parts[1]
        and prefix.startswith("exec sh -c '")
        and prefix.endswith('grep -qF "')
        and middle.startswith('";')
        and middle.endswith('echo "')
        and after.startswith('"; }')
        and after.endswith("'")
    )
    line, key_type, data, comment = z3.Strings("line type blob comment")
    joined = z3.If(
        comment == z3.StringVal(""),
        z3.Concat(key_type, z3.StringVal(" "), data),
        z3.Concat(key_type, z3.StringVal(" "), data, z3.StringVal(" "), comment),
    )
    inner = z3.Concat(
        z3.StringVal(prefix[12:]),
        data,
        z3.StringVal(middle),
        line,
        z3.StringVal(after[:-1]),
    )
    whole = z3.Concat(
        z3.StringVal(prefix), data, z3.StringVal(middle), line, z3.StringVal(after)
    )
    broken = z3.Or(
        z3.Contains(inner, z3.StringVal("'")),
        *(z3.Contains(whole, z3.StringVal(c)) for c in "!\\\n\r"),
        *(z3.Contains(data, z3.StringVal(c)) for c in '"$\x60'),
        *(z3.Contains(line, z3.StringVal(c)) for c in '"$\x60'),
    )
    ok = fixed and z3_unsat(
        z3.InRe(key_type, TYPE_RE),
        z3.InRe(data, BASE64_RE),
        z3.Or(comment == z3.StringVal(""), z3.InRe(comment, COMMENT_RE)),
        line == joined,
        broken,
    )
    report(
        "PROVED" if ok else "REFUTED",
        "posix-command-quoting",
        "every modeled key: one single-quoted word after exec sh -c, no !, "
        'backslash or line break; key text in double quotes has no $ \x60 "',
    )


def windows_literal() -> None:
    before, after = _WINDOWS_SCRIPT.split("@KEY@")
    fixed = before.endswith("$key = '") and after.startswith("'\n")
    fixed = fixed and "$blob = $key.Split(' ')[1]" in after
    line, key_type, data, comment = z3.Strings("line type blob comment")
    joined = z3.If(
        comment == z3.StringVal(""),
        z3.Concat(key_type, z3.StringVal(" "), data),
        z3.Concat(key_type, z3.StringVal(" "), data, z3.StringVal(" "), comment),
    )
    # Split(' ')[1] is the blob when the type and the blob hold no space and
    # the line goes on, if at all, with a space: the type part is concrete.
    fixed = fixed and all(" " not in t for t in KEY_TYPES)
    ends_literal = z3.Or(*(z3.Contains(line, z3.StringVal(c)) for c in "'‘’‚‛\n\r"))
    ok = fixed and z3_unsat(
        z3.InRe(key_type, TYPE_RE),
        z3.InRe(data, BASE64_RE),
        z3.Or(comment == z3.StringVal(""), z3.InRe(comment, COMMENT_RE)),
        line == joined,
        z3.Or(ends_literal, z3.Contains(data, z3.StringVal(" "))),
    )
    report(
        "PROVED" if ok else "REFUTED",
        "windows-key-literal",
        "every modeled key: $key = '<line>' holds no PowerShell quote or "
        "line break, and $key.Split(' ')[1] is the blob",
    )


def new_key_names() -> None:
    # Z3 answers "unknown" for replace_all here, so the proof is exhaustive:
    # new_key_path maps each character on its own (str.replace of one
    # character by one), and that map is injective on every character a valid
    # ID can hold, so it is injective on the strings. Then a bounded check.
    folder = Path(tempfile.gettempdir()) / "fictional-ssh"
    id_chars = [chr(c) for c in range(0x110000) if is_valid_machine_id(f"a{chr(c)}a")]
    mapped = {new_key_path(folder, f"a{c}a").name for c in id_chars}
    injective = id_chars == list("-0123456789abcdefghijklmnopqrstuvwxyz") and len(
        mapped
    ) == len(id_chars)
    seen: dict[str, str] = {}
    bounded = 0
    for length in range(1, 5):
        for chars in itertools.product(id_chars, repeat=length):
            value = "".join(chars)
            if is_valid_machine_id(value):
                bounded += 1
                name = new_key_path(folder, value).name
                injective = injective and seen.setdefault(name, value) == value
    # Exhaustive: every string over the alphabet up to length 6.
    alphabet = "a0-_A. /\\"
    keys.find_ssh_keygen = lambda: "/fictional/ssh-keygen"
    names: dict[str, str] = {}
    ok = True
    count = 0
    for length in range(7):
        for chars in itertools.product(alphabet, repeat=length):
            value = "".join(chars)
            count += 1
            path = new_key_path(folder, value)
            try:
                arguments = keygen_arguments(path, value)
            except KeySetupError:
                ok = ok and not is_valid_machine_id(value)
                continue
            comment = f"ssh-workbench-{value}"
            ok = (
                ok
                and is_valid_machine_id(value)
                and path.parent == folder
                and arguments
                == ["/fictional/ssh-keygen", "-t", "ed25519", "-f", str(path)]
                + ["-C", comment]
                and _COMMENT.fullmatch(comment) is not None
                and not path.name.endswith(".pub")
                and names.setdefault(path.name, value) == value
            )
    report(
        "PROVED" if injective else "REFUTED",
        "new-key-name-injective",
        "all lengths, by the per-character map exhaustive over every code point; "
        f"and all {bounded} valid IDs up to length 4: distinct IDs, distinct names",
    )
    report(
        "BOUNDED" if ok else "REFUTED",
        "keygen-arguments-shape",
        f"all {count} strings over {alphabet!r} up to length 6: valid ID gives "
        "the fixed argv in the folder, else KeySetupError",
    )


CROSSHAIR_TARGET = """
from ssh_workbench.keys import parse_public_key

SAFE = frozenset(%r)


def parsed_line_is_safe(text: str) -> None:
    assert isinstance(text, str)
    key = parse_public_key(text)
    if key is not None:
        assert all(c in SAFE for c in key.line)
"""


def crosshair_parse() -> None:
    with tempfile.TemporaryDirectory(prefix="keys-crosshair-") as folder:
        target = Path(folder) / "keys_crosshair_target.py"
        target.write_text(CROSSHAIR_TARGET % SAFE, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "crosshair", "check"]
            + ["--analysis_kind=asserts", "--per_condition_timeout=60"]
            + ["--report_all", str(target)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            cwd=folder,
        )
    print("  crosshair:", result.stdout.strip().replace(folder, "<tmp>"), flush=True)
    found = result.returncode == 1 or "error:" in result.stdout
    if result.returncode not in (0, 1):
        report("REFUTED", "parse-end-to-end-charset", "CrossHair did not run")
    elif found:
        report("REFUTED", "parse-end-to-end-charset", "CrossHair counterexample")
    else:
        confirmed = "Confirmed over all paths" in result.stdout
        report(
            "PROVED" if confirmed else "BOUNDED",
            "parse-end-to-end-charset",
            "CrossHair on parse_public_key itself, any str, 60 s per condition: "
            "no line outside [A-Za-z0-9+/=._@- ]",
        )


def main() -> int:
    line_charset()
    posix_command_quoting()
    windows_literal()
    new_key_names()
    crosshair_parse()
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
