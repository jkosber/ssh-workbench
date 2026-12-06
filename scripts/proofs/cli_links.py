"""Heavier checks behind tests/test_inv_cli_links.py.

Run from the repository root:

    uv run --locked --with crosshair-tool --with z3-solver \
        python scripts/proofs/cli_links.py

Prints one line per invariant (PROVED, BOUNDED or REFUTED, the name, the
scope) and exits 1 if any is refuted. Fictional data and temporary folders
only; no browser, SSH or network.
"""

import contextlib
import os
import subprocess
import sys
import tempfile
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "scripts", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from ssh_workbench import cli  # noqa: E402
from ssh_workbench.config import ConfigError, validate_http_url  # noqa: E402
from ssh_workbench.display import display_text  # noqa: E402

LAST_CODE_POINT = 0x10FFFF
HELP_ENCODINGS = ("utf-8", "cp1252", "ascii", "latin-1", "cp437", "cp850")
URL_ALPHABET = "htps:/aH"
URL_MAX = 8
SCHEME_ALPHABET = "hHtTpPsS:-+.1"
SCHEME_MAX = 6
SCHEME_SUFFIX = "//a/"
results: list[tuple[str, str, str]] = []


def report(verdict: str, name: str, scope: str) -> None:
    results.append((verdict, name, scope))
    print(f"{verdict} {name}: {scope}", flush=True)


# validator: exact value or ConfigError, and an http(s):// prefix -------------


def url_failures(prefix: str, alphabet: str, longest: int, suffix: str) -> list:
    """Every string prefix + w + suffix, w over the alphabet, len(w) <= longest."""
    failures = []
    checked = accepted = 0
    for length in range(longest + 1):
        for letters in product(alphabet, repeat=length):
            value = prefix + "".join(letters) + suffix
            checked += 1
            try:
                result = validate_http_url(value)
            except ConfigError:
                continue
            except Exception as error:  # any other exception breaks the contract
                failures.append((value, type(error).__name__))
                continue
            accepted += 1
            lowered = value.lower()
            if result is not value or not lowered.startswith(("http://", "https://")):
                failures.append((value, "accepted without an http(s):// prefix"))
    return [checked, accepted, failures]


def validator_bounded() -> None:
    jobs = [("", URL_ALPHABET, 1, "")]  # lengths 0 and 1
    jobs += [
        (a + b, URL_ALPHABET, URL_MAX - 2, "")
        for a in URL_ALPHABET
        for b in URL_ALPHABET
    ]
    jobs += [
        (c, SCHEME_ALPHABET, SCHEME_MAX - 1, SCHEME_SUFFIX) for c in SCHEME_ALPHABET
    ]
    jobs += [("", SCHEME_ALPHABET, 0, SCHEME_SUFFIX)]
    with ProcessPoolExecutor(max_workers=4) as pool:
        parts = list(pool.map(url_failures, *zip(*jobs, strict=True)))
    checked = sum(part[0] for part in parts)
    accepted = sum(part[1] for part in parts)
    failures = [failure for part in parts for failure in part[2]]
    expected = sum(len(URL_ALPHABET) ** n for n in range(URL_MAX + 1))
    expected += sum(len(SCHEME_ALPHABET) ** n for n in range(SCHEME_MAX + 1))
    assert checked == expected, (checked, expected)
    scope = (
        f"every string over {URL_ALPHABET!r} up to length {URL_MAX}, and every "
        f"w+{SCHEME_SUFFIX!r} with w over {SCHEME_ALPHABET!r} up to length "
        f"{SCHEME_MAX}: {checked} strings, {accepted} accepted"
    )
    if failures:
        report("REFUTED", "validator-exact-http-prefix", f"{failures[:3]} in {scope}")
    else:
        report("BOUNDED", "validator-exact-http-prefix", scope)


# display_text: per code point, then by concatenation -------------------------


def display_proof() -> None:
    failures = []
    pieces = []
    for point in range(LAST_CODE_POINT + 1):
        char = chr(point)
        shown = display_text(char)
        pieces.append(shown)
        printable = char.isprintable()
        if (
            not shown.isprintable()
            or "\n" in shown
            or (shown == char) is not printable
            or (not printable and len(shown) < 2)
        ):
            failures.append(hex(point))
    # display_text maps each character on its own and joins the results, so
    # the per-code-point facts extend to every string; check that once.
    every = "".join(map(chr, range(LAST_CODE_POINT + 1)))
    if display_text(every) != "".join(pieces):
        failures.append("concatenation")
    scope = (
        f"all {LAST_CODE_POINT + 1} code points (Python {sys.version.split()[0]}, "
        f"Unicode {unicodedata.unidata_version}), every string by concatenation"
    )
    if failures:
        report(
            "REFUTED", "display-text-printable-identity", f"{failures[:5]} in {scope}"
        )
    else:
        report("PROVED", "display-text-printable-identity", scope)


# cli._help_text: encodable in the stdout encoding, printable, one line --------


class FictionalStdout:
    def __init__(self, encoding: str) -> None:
        self.encoding = encoding


def help_text_proof() -> None:
    failures = []
    every = "".join(map(chr, range(LAST_CODE_POINT + 1)))
    for encoding in HELP_ENCODINGS:
        saved = sys.stdout
        sys.stdout = FictionalStdout(encoding)
        try:
            # _help_text reads only str(path); a str stands for any Path text.
            pieces = [
                cli._help_text(chr(point)) for point in range(LAST_CODE_POINT + 1)
            ]
            whole = cli._help_text(every)
        finally:
            sys.stdout = saved
        for point, shown in enumerate(pieces):
            try:
                shown.encode(encoding)
            except UnicodeEncodeError:
                failures.append((encoding, hex(point), "unencodable"))
                continue
            if not shown.isprintable() or "\n" in shown:
                failures.append((encoding, hex(point), "not one printable line"))
        if whole != "".join(pieces):
            failures.append((encoding, "concatenation"))
    scope = (
        f"all {LAST_CODE_POINT + 1} code points x stdout encodings "
        f"{', '.join(HELP_ENCODINGS)}; every string by concatenation"
    )
    if failures:
        report("REFUTED", "help-path-encodable-one-line", f"{failures[:5]} in {scope}")
    else:
        report("PROVED", "help-path-encodable-one-line", scope)


# cli.main: exit outcomes for every short argv --------------------------------


def argv_bounded() -> list[tuple[str, ...]]:
    from test_inv_cli_links import TOKENS, check_outcome, run_main

    failures = []
    exiting = []
    count = 0
    for default in ("absent", "valid", "invalid"):
        for length in range(4):
            for tokens in product(TOKENS, repeat=length):
                count += 1
                try:
                    outcome, out, err, started, _ = run_main(tokens, default)
                    check_outcome(outcome, out, err, started)
                except AssertionError as error:
                    failures.append((default, tokens, str(error)[:80]))
                    continue
                except Exception as error:
                    failures.append((default, tokens, type(error).__name__))
                    continue
                if default == "absent" and length <= 1 and outcome[0] == "exit":
                    exiting.append(tokens)
    scope = (
        f"every argv of 0-3 tokens from {len(TOKENS)} tokens x default file "
        f"absent/valid/invalid: {count} runs"
    )
    if failures:
        report("REFUTED", "cli-three-outcomes-no-writes", f"{failures[:3]} in {scope}")
    else:
        report("BOUNDED", "cli-three-outcomes-no-writes", scope)
    return exiting


def module_entry_bounded(exiting: list[tuple[str, ...]]) -> None:
    """python -m ssh_workbench exits with the code main raised, same output."""
    from test_inv_cli_links import run_main

    failures = []
    for tokens in exiting:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "valid.toml").write_text("", encoding="utf-8")
            (folder / "invalid.toml").write_text("fictional = [", encoding="utf-8")
            (folder / "folder").mkdir()
            (folder / "user").mkdir()
            argv = [
                token.replace("<valid>", str(folder / "valid.toml"))
                .replace("<missing>", str(folder / "missing.toml"))
                .replace("<invalid>", str(folder / "invalid.toml"))
                .replace("<folder>", str(folder / "folder"))
                for token in tokens
            ]
            if any("<valid>" in token for token in tokens):
                continue  # a valid file would start the TUI in a child process
            environment = {
                key: value
                for key, value in os.environ.items()
                if key not in ("FORCE_COLOR", "PYTHONPATH")
            } | {
                "XDG_CONFIG_HOME": str(folder / "user"),
                "APPDATA": str(folder / "user"),
                "SSH_WORKBENCH_SSH_DIR": str(folder / "ssh"),
                "NO_COLOR": "1",
                "COLUMNS": "80",
            }
            child = subprocess.run(
                [sys.executable, "-m", "ssh_workbench", *argv],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                env=environment,
                check=False,
            )
            expected_code = run_main(tokens, "absent")[0][1]
            if child.returncode != expected_code or "Traceback" in child.stderr:
                failures.append((tokens, child.returncode, expected_code))
    scope = f"the {len(exiting)} exiting argv of 0-1 tokens, default file absent"
    if failures:
        report("REFUTED", "module-entry-exit-code", f"{failures[:3]} in {scope}")
    else:
        report("BOUNDED", "module-entry-exit-code", scope)


def main() -> int:
    with contextlib.chdir(ROOT):
        validator_bounded()
        display_proof()
        help_text_proof()
        module_entry_bounded(argv_bounded())
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
