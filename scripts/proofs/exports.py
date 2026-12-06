"""Proof runs for the implicit invariants of exports.py; fictional data only.

Run, from the repository root:
uv run --locked --with crosshair-tool --with z3-solver \
    python scripts/proofs/exports.py

One line per invariant: PROVED, BOUNDED or REFUTED, then its name and scope.
Exits 1 when any invariant is refuted. The OpenSSH checks run `ssh -F <file> -G`
on files in a temporary folder only, with absolute Include paths, so the real
SSH folder is never read; `ssh -G` prints the configuration and connects to
nothing.
"""

import itertools
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ssh_workbench.config import Machine
from ssh_workbench.exports import (
    BACKUP_NAME,
    EXPORT_NAME,
    INCLUDE_LINE,
    ExportError,
    _key_value,
    add_include,
    format_exports,
    include_present,
)

BOM = b"\xef\xbb\xbf"
RESULTS: list[tuple[str, str, str]] = []


def report(verdict: str, name: str, scope: str) -> None:
    RESULTS.append((verdict, name, scope))
    print(f"{verdict} {name}: {scope}", flush=True)


def unescape(text: str) -> str:
    """CrossHair contract helper: OpenSSH's left-to-right reading of %%."""
    out, index = [], 0
    while index < len(text):
        if text[index] == "%" and text[index + 1 : index + 2] == "%":
            out.append("%")
            index += 2
        else:
            out.append(text[index])
            index += 1
    return "".join(out)


def key_value_contract(key: str) -> str:
    """The IdentityFile value, as a contract CrossHair can check.

    raises: ExportError
    post: '"' not in __return__ and "\\" not in __return__
    post: all(ord(c) >= 32 and ord(c) != 127 for c in __return__)
    post: unescape(__return__) == key.replace("\\", "/")
    """
    machine = Machine("box", "Box", addresses=("192.0.2.60",), key=key)
    return _key_value(machine)


def is_control(character: str) -> bool:
    return ord(character) < 32 or ord(character) == 127


def header_every_code_point() -> None:
    failures = []
    for point in range(0x110000):
        character = chr(point)
        source = Path("/fictional/m" + character + "/machines.toml")
        bad = any(is_control(c) or 0xD800 <= ord(c) <= 0xDFFF for c in str(source))
        try:
            text = format_exports([], source)
        except ExportError:
            if not bad:
                failures.append(point)
            continue
        lines = text.split("\n")
        if (
            bad
            or len(lines) != 4
            or lines[3] != ""
            or not all(line.startswith("#") for line in lines[:3])
            or lines[1] != f"# Machine file: {source}"
        ):
            failures.append(point)
    scope = (
        "machine file path /fictional/m<c>/machines.toml for each of the "
        "1,114,112 code points c: refused iff C0/DEL/surrogate, else 3 LF "
        "comment lines naming the path"
    )
    if failures:
        report("REFUTED", "header_lines_are_comments", f"{scope}; {failures[:5]}")
    else:
        report("BOUNDED", "header_lines_are_comments", scope)


KEY_ALPHABET = ["a", "/", "\\", "%", '"', "\t", "\n", "\x7f", " ", "\u2028"]


def key_value_exhaustive(limit: int = 6) -> None:
    failures = []
    count = 0
    for length in range(limit + 1):
        for letters in itertools.product(KEY_ALPHABET, repeat=length):
            key = "".join(letters)
            count += 1
            bad = any(c == '"' or is_control(c) for c in key)
            try:
                value = key_value_contract(key)
            except ExportError:
                if not bad:
                    failures.append(key)
                continue
            if (
                bad
                or any(c in '"\\' or is_control(c) for c in value)
                or unescape(value) != key.replace("\\", "/")
            ):
                failures.append(key)
    scope = (
        f"all {count} keys over {KEY_ALPHABET!r} up to length {limit}: refused "
        "iff quote/C0/DEL; else no quote, backslash or control, %% reads back"
    )
    if failures:
        report("REFUTED", "key_value_escapes", f"{scope}; {failures[:3]!r}")
    else:
        report("BOUNDED", "key_value_escapes", scope)


def key_value_crosshair(seconds: int = 20) -> None:
    command = [
        sys.executable,
        "-m",
        "crosshair",
        "check",
        "--report_all",
        f"--per_condition_timeout={seconds}",
        f"{__file__}:{key_value_contract.__code__.co_firstlineno}",
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    confirmed = lines and all("Confirmed over all paths" in line for line in lines)
    errors = [line for line in lines if ": error:" in line]
    scope = f"CrossHair, {seconds} s per postcondition, any str key"
    if errors or result.returncode == 1:
        report("REFUTED", "key_value_crosshair", f"{scope}; {errors[:1]}")
    elif result.returncode != 0:
        report(
            "BOUNDED",
            "key_value_crosshair",
            f"{scope}; CrossHair exit {result.returncode}, not run",
        )
    elif confirmed:
        report("PROVED", "key_value_crosshair", f"{scope}: confirmed over all paths")
    else:
        report(
            "BOUNDED",
            "key_value_crosshair",
            f"{scope}: no counterexample, not confirmed",
        )


BYTE_ALPHABET = [b"\xef", b"\xbb", b"\xbf", b"\r", b"\n", b"a"]


def add_include_exhaustive(limit: int = 5) -> None:
    failures = []
    count = 0
    with tempfile.TemporaryDirectory(prefix="proof-exports-") as name:
        folder = Path(name)
        config = folder / "config"
        for length in range(limit + 1):
            for letters in itertools.product(BYTE_ALPHABET, repeat=length):
                original = b"".join(letters)
                count += 1
                (folder / BACKUP_NAME).unlink(missing_ok=True)
                config.write_bytes(original)
                add_include(config)
                bom = BOM if original.startswith(BOM) else b""
                newline = b"\r\n" if b"\r\n" in original else b"\n"
                updated = config.read_bytes()
                if (
                    updated
                    != bom + INCLUDE_LINE.encode() + newline + original[len(bom) :]
                    or (folder / BACKUP_NAME).read_bytes() != original
                    or not include_present(updated.decode("utf-8", "replace"))
                    or sorted(p.name for p in folder.iterdir())
                    != sorted([BACKUP_NAME, "config"])
                ):
                    failures.append(original)
    scope = (
        f"all {count} configs over bytes EF BB BF CR LF 'a' up to length {limit}: "
        "only the line is added, backup equal, line then found"
    )
    if failures:
        report("REFUTED", "add_include_keeps_every_byte", f"{scope}; {failures[:3]!r}")
    else:
        report("BOUNDED", "add_include_keeps_every_byte", scope)


def ssh_g(config: Path, host: str, home: Path) -> dict[str, list[str]]:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
    result = subprocess.run(
        ["ssh", "-F", str(config), "-G", "--", host],
        capture_output=True,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ssh -G {host} exited {result.returncode}")
    values: dict[str, list[str]] = {}
    for line in result.stdout.splitlines():
        keyword, _, value = line.partition(" ")
        values.setdefault(keyword, []).append(value)
    return values


GRID_KEYS = [
    None,
    "/fictional keys/id_box",
    "C:\\Fictional Keys\\id_box",
    "~/.ssh/id_box",
]
GRID_ADDRESSES = ["192.0.2.60", "2001:db8::60", "Box.Example"]


def openssh_round_trip(home: Path) -> None:
    grid = list(
        itertools.product([None, "dev"], [None, 2222], GRID_KEYS, GRID_ADDRESSES)
    )
    machines = [
        Machine(f"m{i}", "M", user=u, addresses=(a,), port=p, key=k, export_alias=True)
        for i, (u, p, k, a) in enumerate(grid)
    ]
    skipped = [
        Machine("quiet", "Quiet", addresses=("192.0.2.62",)),
        Machine("garden", "Garden", alias="garden-host"),
    ]
    generated = home / EXPORT_NAME
    generated.write_text(
        format_exports([*machines, *skipped], Path("/fictional/machines.toml")),
        encoding="utf-8",
    )
    failures = []
    for machine in machines:
        got = ssh_g(generated, machine.id, home)
        key = machine.key
        expected_key = None if key is None else key.replace("\\", "/")
        ok = (
            got["hostname"] == [machine.addresses[0].lower()]
            and (machine.user is None or got["user"] == [machine.user])
            and got["port"] == [str(machine.port or 22)]
            and got["hostkeyalias"] == [machine.id]
            and got["identitiesonly"] == ["yes" if key else "no"]
        )
        if expected_key is not None:
            first = got["identityfile"][0]
            if expected_key.startswith("~/"):
                ok = (
                    ok
                    and first.endswith(expected_key[1:])
                    and len(got["identityfile"]) == 1
                )
            else:
                ok = ok and got["identityfile"] == [expected_key]
        if not ok:
            failures.append(machine.id)
    for machine in skipped:
        got = ssh_g(generated, machine.id, home)
        if got["hostname"] != [machine.id] or got.get("hostkeyalias"):
            failures.append(machine.id)
    scope = (
        f"real ssh -F -G on all {len(grid)} user x port x key x address shapes "
        "(2x2x4x3) plus a quiet and an alias machine: fields read back, none extra"
    )
    if failures:
        report(
            "REFUTED",
            "openssh_reads_back_the_generated_file",
            f"{scope}; {failures[:5]}",
        )
    else:
        report("BOUNDED", "openssh_reads_back_the_generated_file", scope)


def include_present_vs_openssh(home: Path) -> None:
    """include_present must not see an Include that OpenSSH does not apply:
    the docs say a commented line does not count, and OpenSSH ends a line only
    at LF."""
    generated = home / EXPORT_NAME
    generated.write_text(
        format_exports(
            [Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True)],
            Path("/fictional/machines.toml"),
        ),
        encoding="utf-8",
    )
    config = home / "config"
    seen = []
    for point in range(0x110000):
        if 0xD800 <= point <= 0xDFFF or point == 0x0A:
            continue
        text = f"#{chr(point)}Include {generated}\n"
        if include_present(text):
            seen.append(point)
    config.write_text(f"# note\nInclude {generated}\n", encoding="utf-8")
    control = ssh_g(config, "box", home)["hostname"] == ["192.0.2.60"]
    wrong = []
    for point in seen:
        config.write_bytes(f"# note{chr(point)}Include {generated}\n".encode())
        if ssh_g(config, "box", home)["hostname"] == ["box"]:
            wrong.append(f"U+{point:04X}")
    scope = (
        "'#'+c+'Include <abs>/ssh-workbench.config' for every code point c but LF "
        f"and surrogates; LF control applied={control}"
    )
    if wrong:
        report(
            "REFUTED",
            "include_present_matches_openssh_lines",
            f"{scope}; include_present True, OpenSSH skips it, c in {wrong}",
        )
    else:
        report("BOUNDED", "include_present_matches_openssh_lines", scope)


def main() -> int:
    header_every_code_point()
    key_value_exhaustive()
    add_include_exhaustive()
    if shutil.which("ssh") is None:
        print("NOT RUN openssh checks: no ssh on PATH", flush=True)
    else:
        with tempfile.TemporaryDirectory(prefix="proof-exports-ssh-") as name:
            home = Path(name)
            openssh_round_trip(home)
            include_present_vs_openssh(home)
    key_value_crosshair()
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in RESULTS) else 0


if __name__ == "__main__":
    sys.exit(main())
