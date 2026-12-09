"""Machine-checked invariants of the list and details view helpers in app.py
and details.py.

Run from the repository, on one line:

    uv run --locked --with crosshair-tool --with z3-solver
        python scripts/proofs/app_view.py

Prints one line per invariant: PROVED, BOUNDED or REFUTED, then its name and
its scope. Exits 1 when any is refuted. Fictional data only. CrossHair runs
first, as a child process on this file; then every process, socket and
browser entry point is rejected and the layout sweep runs the app headless
with the user folders and the SSH folder in a temporary folder.
"""

import asyncio
import importlib.util
import itertools
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from math import ceil
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from textual.content import Content

from ssh_workbench.app import (
    SUMMARY_ORDER,
    TARGET_BREAKS,
    URL_BREAKS,
    KeyFooter,
    LinkBlock,
    SSHWorkbenchApp,
    details_width,
    wrap_target,
    wrap_url,
)
from ssh_workbench.config import Link, Machine
from ssh_workbench.status import MachineStatus, State

SCRIPTS = Path(__file__).resolve().parents[1]
results: list[tuple[str, str, str]] = []


def report(verdict: str, name: str, scope: str) -> None:
    results.append((verdict, name, scope))
    print(f"{verdict} {name}: {scope}", flush=True)


# The footer -----------------------------------------------------------------


def footer_rows(width: int, keys: int) -> int:
    """Rows of the footer grid for keys keys on a terminal width columns wide.

    pre: 1 <= keys <= 9
    post: 1 <= __return__ <= 3
    """
    columns = KeyFooter.columns_for(width, keys)
    return -(-keys // columns)


def check_footer() -> None:
    """CrossHair over all paths of columns_for; the footer shows at most nine
    keys (docs/architecture.md)."""
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "crosshair",
            "check",
            "--report_all",
            "--analysis_kind=PEP316",
            "--per_condition_timeout=60",
            f"{__file__}:{footer_rows.__code__.co_firstlineno}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    output = (run.stdout + run.stderr).strip()
    print(f"  crosshair exit {run.returncode}: {output}")
    name = "footer-one-to-three-rows"
    if run.returncode == 0 and "Confirmed over all paths" in output:
        report("PROVED", name, "every int width, keys 1..9 (CrossHair, all paths)")
        return
    for keys, width in itertools.product(range(1, 10), range(-5, 2001)):
        assert 1 <= ceil(keys / KeyFooter.columns_for(width, keys)) <= 3
    report("BOUNDED", name, "keys 1..9, width -5..2000 (CrossHair did not finish)")


# The details pane's width -------------------------------------------------------


def check_details_width() -> None:
    """The details stack exactly under 48 columns and from 60 to 78, and from
    60 columns the list pane takes 24 to 80 columns, at most half."""
    name = "details-stack-under-48-and-60-to-78"
    for width in range(200):
        details = details_width(width)
        assert (details < 48) is (width < 48 or 60 <= width <= 78), width
        if width >= 60:
            assert 24 <= width - details <= min(80, width // 2), width
    import z3

    # Python's int(width * 0.4): width converted exactly (below 2**53), times
    # the double nearest 0.4, rounded to nearest even, then truncated.
    width = z3.BitVec("width", 64)
    double = z3.Float64()
    product = z3.fpMul(
        z3.RNE(),
        z3.fpSignedToFP(z3.RNE(), width, double),
        z3.FPVal(0.4, double),
    )
    solver = z3.Solver()
    solver.add(width >= 200, width <= 2**53)
    solver.add(z3.fpLT(product, z3.FPVal(80.0, double)))
    verdict = solver.check()
    print(f"  z3: int(width * 0.4) < 80 for some width in [200, 2**53]: {verdict}")
    # With int(width * 0.4) >= 80 and width >= 130 the list takes exactly 80
    # columns, so the details take width - 80 >= 120: never stacked.
    for width in range(200, 200_001):
        assert details_width(width) == width - 80, width
    if verdict == z3.unsat:
        report(
            "PROVED",
            name,
            "every width 0..2**53: exhaustive below 200, Z3 floating point above",
        )
    else:
        report("BOUNDED", name, "width 0..200000, exhaustive (Z3 did not prove)")


# Wrapping --------------------------------------------------------------------

CELLS: dict[str, int] = {}


def cells(text: str) -> int:
    total = 0
    for character in text:
        if character not in CELLS:
            CELLS[character] = Content(character).cell_length
        total += CELLS[character]
    return total


def starts(lines: list[str]) -> list[int]:
    found, index = [], 0
    for line in lines:
        found.append(index)
        index += len(line)
    return found


def widest_fit(text: str, start: int, width: int) -> int:
    end, used = start + 1, cells(text[start])
    while end < len(text) and used + cells(text[end]) <= width:
        used += cells(text[end])
        end += 1
    return end


def scheme_slashes(text: str) -> set[int]:
    head, separator, _ = text.partition("://")
    if separator and re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", head):
        return {len(head) + 1, len(head) + 2}
    return set()


def texts(alphabet: str, longest: int) -> list[str]:
    return [
        "".join(letters)
        for length in range(longest + 1)
        for letters in itertools.product(alphabet, repeat=length)
    ]


URL_ALPHABET = "a1/.:東"


def check_wrap_url() -> None:
    """Every string over URL_ALPHABET up to 6 characters, every width 1..13:
    the lines join to the text, none is empty or wider than the width, and
    each break is where the docstring says. The alphabet stands for every
    character the code tells apart: / for /?&#, . for . and -, : for the
    scheme, a letter and a digit for a scheme's first character, a wide
    character for cells."""
    name = "wrap-url-round-trip-width-and-break-rule"
    slash_starts: list[tuple[str, int, list[str]]] = []
    count = 0
    for text in texts(URL_ALPHABET, 6):
        kept = scheme_slashes(text)
        for width in range(1, 14):
            lines = wrap_url(text, width)
            count += 1
            assert "".join(lines) == text, (text, width)
            assert all(lines) or lines == [""], (text, width)
            assert all(cells(line) <= max(width, 2) for line in lines), (text, width)
            assert all(cells(line) == Content(line).cell_length for line in lines)
            bounds = starts(lines)
            for start, line in zip(bounds, lines[:-1]):
                end = start + len(line)
                fit = widest_fit(text, start, max(width, 2))
                reach = [i for i in range(start + 1, fit + 1) if i not in kept]
                first = [i for i in reach if text[i] in URL_BREAKS[0]]
                second = [i for i in reach if text[i] in URL_BREAKS[1]]
                expected = first[-1] if first else second[-1] if second else fit
                assert end == expected, (text, width, lines)
            if kept & set(bounds):
                slash_starts.append((text, width, lines))
    report(
        "BOUNDED",
        name,
        f"all {count} (text, width): alphabet {URL_ALPHABET!r}, "
        "length <= 6, width 1..13",
    )
    slash_starts.sort(key=lambda found: (len(found[0]), found[1]))
    print(f"  scheme slash starts a line in {len(slash_starts)} cases")
    # wrap_url's docstring: from a width of the scheme's length plus 3.
    gaps = [
        max(width, 2) - len(text.partition("://")[0]) for text, width, _ in slash_starts
    ]
    if gaps:
        print(f"  largest width - len(scheme) with a slash start: {max(gaps)}")
    name = "wrap-url-scheme-slashes-from-scheme-plus-3"
    above = [found for found, gap in zip(slash_starts, gaps) if gap >= 3]
    if above:
        text, width, lines = above[0]
        report("REFUTED", name, f"wrap_url({text!r}, {width}) == {lines!r}")
        return
    # A stricter wrap_url can leave none at len(scheme) + 2, or none at all.
    if 2 in gaps:
        text, width, lines = slash_starts[gaps.index(2)]
        below = (
            f"{len(slash_starts)} below it do, such as "
            f"wrap_url({text!r}, {width}) == {lines!r} at len(scheme) + 2"
        )
    elif slash_starts:
        below = f"{len(slash_starts)} below it do, none at len(scheme) + 2"
    else:
        below = "none below it does either"
    report(
        "BOUNDED",
        name,
        "same domain: no line starts at a leading scheme's slash from width "
        f"len(scheme) + 3; {below}",
    )


# A heart that a variation selector widens to two cells, a combining accent,
# a wide character and a break.
CELL_ALPHABET = "a/\u2764\ufe0f\u0301東"


def check_wrap_url_cells() -> None:
    """Lines within the width in Content.cell_length, for text whose cell
    length is the sum of its characters' cells, as wrap_url's docstring
    says. A variation selector after the heart breaks that sum, and those
    texts are left out."""
    name = "wrap-url-lines-within-width-in-cells"
    count = 0
    left_out: list[str] = []
    for text in texts(CELL_ALPHABET, 5):
        if Content(text).cell_length != cells(text):
            left_out.append(text)
            continue
        for width in range(1, 9):
            lines = wrap_url(text, width)
            count += 1
            widest = max(Content(line).cell_length for line in lines)
            if widest > max(width, 2):
                report("REFUTED", name, f"wrap_url({text!r}, {width}) == {lines!r}")
                return
    report(
        "BOUNDED",
        name,
        f"all {count} (text, width): alphabet {ascii(CELL_ALPHABET)}, length <= 5, "
        f"width 1..8, cells adding up; {len(left_out)} texts left out, the "
        f"shortest {ascii(min(left_out, key=len))}",
    )


VIEW = SSHWorkbenchApp()


def target(
    user: str | None, address: str, port: int | None
) -> tuple[str, int, int | None]:
    machine = Machine("box", "Box", user=user, addresses=(address,), port=port)
    return VIEW._direct_target(machine)


def check_target_lines(
    text: str, width: int, host_at: int, port_at: int | None
) -> list[str]:
    lines = wrap_target(text, width, host_at, port_at)
    assert "".join(lines) == text
    assert all(cells(line) <= max(width, 2) for line in lines)
    bounds = starts(lines)
    if port_at is not None and width >= len(text) - port_at:
        assert bounds[-1] <= port_at
    for start, line in zip(bounds, lines[:-1]):
        end = start + len(line)
        if start < host_at < end:
            assert end == port_at
        assert (
            end in (port_at, host_at, widest_fit(text, start, max(width, 2)))
            or text[end] in TARGET_BREAKS
            or (text[end - 1] == ":" and text[end] != ":")
        ), (text, width, lines)
    return lines


def check_wrap_target() -> None:
    name = "wrap-target-round-trip-port-whole-at-rule"
    count = 0
    for address in texts("a.:", 7)[1:]:
        for user, port in itertools.product((None, "u", "ab"), (None, 7, 2222)):
            text, host_at, port_at = target(user, address, port)
            for width in range(1, len(text) + 2):
                check_target_lines(text, width, host_at, port_at)
                count += 1
    report(
        "BOUNDED",
        name,
        f"all {count} (target, width): address over 'a.:' length 1..7 "
        "(- acts as .), user none/u/ab, port none/7/2222, width 1..len+1",
    )


def check_ipv6() -> None:
    import ipaddress

    name = "wrap-target-no-ipv6-row-starts-with-a-colon-from-7"
    count = 0
    addresses = [
        str(ipaddress.IPv6Address(":".join(groups)))
        for groups in itertools.product(("0", "1", "1234"), repeat=8)
    ]
    addresses += [
        f"::ffff:{a}.{b}.{c}.{d}"
        for a, b, c, d in itertools.product(("0", "1", "12", "123"), repeat=4)
    ]
    for address in addresses:
        for user, port in itertools.product((None, "admin"), (None, 2222)):
            if port is None and address.startswith(":"):
                continue
            text, host_at, port_at = target(user, address, port)
            for width in range(7, len(text) + 1):
                lines = check_target_lines(text, width, host_at, port_at)
                for start, line in zip(starts(lines), lines):
                    assert not line.startswith(":") or start == port_at, (text, width)
                count += 1
    report(
        "BOUNDED",
        name,
        f"all {count} (target, width): every address with 8 groups from 0/1/1234 "
        "and ::ffff:a.b.c.d (a-d from 0/1/12/123), user none/admin, port "
        "none/2222, width 7..len; unbracketed addresses starting with : excluded",
    )


# The header summary --------------------------------------------------------------


def check_summary(states: list[State], width: int, plain: str) -> None:
    count = len(states)
    room = width - len("SSH Workbench") - 4
    present = [state for state in SUMMARY_ORDER if state in states]
    label = f"{count} machine{'' if count == 1 else 's'}"
    if len(set(states)) == 1 and states[0] in (State.ONLINE, State.NOT_CHECKED):
        phrase = "all online" if states[0] is State.ONLINE else "not checked"
        assert plain in (f"{label} · {phrase}", label, str(count))
        assert plain == str(count) or cells(plain) <= room
        return
    symbols = f"{count} ·" + "".join(
        f" {state.symbol}{states.count(state)}" for state in present
    )
    if plain == symbols:
        if present:
            most = present[0]
            first = f"{label} · {most.symbol} {states.count(most)} {most.word}"
            assert cells(first) > room
        return
    assert cells(plain) <= room
    label_shown, *entries = plain.split(" · ")
    assert label_shown == label
    assert entries, plain
    assert entries == [
        f"{state.symbol} {states.count(state)} {state.word}"
        for state in present[: len(entries)]
    ]


def check_summaries() -> None:
    name = "summary-fits-or-falls-back-most-urgent-first"
    count = 0
    for numbers in itertools.product(range(3), repeat=len(State)):
        states = [state for state, number in zip(State, numbers) for _ in range(number)]
        if not states:
            continue
        VIEW.machines = tuple(
            Machine(f"m{i}", f"M{i}", alias=f"m{i}-host") for i in range(len(states))
        )
        VIEW._statuses = {f"m{i}": MachineStatus(s) for i, s in enumerate(states)}
        for width in range(101):
            check_summary(states, width, VIEW._summary(width).plain)
            count += 1
    report(
        "BOUNDED",
        name,
        f"all {count} (statuses, width): 0..2 machines in each of the 6 states, "
        "width 0..100",
    )


# The layout at every width -----------------------------------------------------------

SWEEP_MACHINES = (
    Machine(
        "studio-box",
        "Studio box",
        user="studio",
        addresses=("studio-box.example.com", "192.0.2.40"),
        port=2222,
        key="~/.ssh/id_ed25519_studio_box",
        links=(
            Link("Dashboard", "https://192.0.2.40:8006"),
            Link("Status page", "https://studio-box.example.com/status"),
        ),
    ),
    Machine("garden-demo", "Garden demo", alias="garden-demo-host"),
    Machine("lab", "Lab", addresses=("2001:db8::40",), port=2200),
)


def layout_problems(app: SSHWorkbenchApp, width: int, height: int) -> list[str]:
    problems = []
    screen = app.screen
    parts = [
        app.query_one("#app-header").region,
        app.query_one("#panes").region,
        app.query_one("#result-line").region,
        app.query_one("KeyFooter").region,
    ]
    if parts[0].y != 0 or parts[-1].bottom != height:
        problems.append("not tiled top to bottom")
    if any(upper.bottom != lower.y for upper, lower in zip(parts, parts[1:])):
        problems.append("gap or overlap between parts")
    if not all(part.x == 0 and part.width == width for part in parts):
        problems.append("a part is not full width")
    if parts[-1].height > 3:
        problems.append(f"footer {parts[-1].height} rows")
    keys = list(app.query("FooterKey"))
    if not keys or not all(screen.region.contains_region(key.region) for key in keys):
        problems.append("a footer key is off screen")
    details = app.query_one("#details-pane").region
    listing = app.query_one("#list-pane").region
    if details.width != details_width(width):
        problems.append(f"details {details.width} != {details_width(width)}")
    stacked = details_width(width) < 48
    if app.query_one("#machine-details").has_class("-stacked") is not stacked:
        problems.append("-stacked class")
    if app.query_one(LinkBlock).stacked is not stacked:
        problems.append("LinkBlock.stacked")
    if width < 60:
        if listing.bottom != details.y or listing.width != width:
            problems.append("narrow panes not stacked")
    elif details.x != listing.right or listing.width > width // 2:
        problems.append("panes not side by side")
    targets = [target.region.width for target in app.query(".row-target")]
    if (width >= 100) is not all(targets) or (width < 100 and any(targets)):
        problems.append("row targets")
    return problems


async def sweep(sizes: list[tuple[int, int]]) -> list[str]:
    failures = []
    app = SSHWorkbenchApp(SWEEP_MACHINES)
    async with app.run_test(size=sizes[0]) as pilot:
        for width, height in sizes:
            await pilot.resize_terminal(width, height)
            problems: list[str] = ["not settled"]
            # Settled within 2 seconds: Textual can keep the previous
            # arrangement for one frame after a resize.
            for _ in range(200):
                await pilot.pause()
                problems = layout_problems(app, width, height)
                if not problems:
                    break
            if problems:
                failures.append(f"{width}x{height}: {problems}")
    return failures


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # capture_look imports external_boundaries by name.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def install_guards() -> None:
    boundaries = load_script("external_boundaries")

    def reject(*args: object, **kwargs: object) -> None:
        raise AssertionError("Unexpected external action in the proof")

    for boundary in boundaries.EXTERNAL_BOUNDARIES:
        patch(boundary, side_effect=reject).start()
    if hasattr(os, "startfile"):
        patch(boundaries.WINDOWS_OPENER, side_effect=reject).start()


def check_layout() -> None:
    name = "layout-rules-at-every-width"
    # Every width at two heights, then the size matrix of scripts/capture_look.py.
    sizes = [(width, height) for height in (24, 16) for width in range(40, 221)]
    sizes += list(load_script("capture_look").SIZES)
    with tempfile.TemporaryDirectory(prefix="ssh-workbench-proof-") as folder:
        environment = {
            "APPDATA": folder,
            "XDG_CONFIG_HOME": folder,
            "SSH_WORKBENCH_SSH_DIR": str(Path(folder) / "ssh"),
        }
        with patch.dict(os.environ, environment):
            failures = asyncio.run(sweep(sizes))
    for failure in failures[:10]:
        print(f"  {failure}")
    scope = (
        "every width 40..220 at heights 24 and 16 and the 11 size-matrix sizes, "
        "one app resized: tiled parts, "
        "footer <= 3 rows on screen, details width = details_width, -stacked, "
        "stacked or side-by-side panes, row targets from 100"
    )
    if failures:
        report("REFUTED", name, f"{len(failures)} sizes fail; {scope}")
    else:
        report("BOUNDED", name, scope)


def main() -> int:
    steps: list[Callable[[], None]] = [
        check_footer,
        check_details_width,
        check_wrap_url,
        check_wrap_url_cells,
        check_wrap_target,
        check_ipv6,
        check_summaries,
    ]
    for step in steps:
        step()
    install_guards()
    check_layout()
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
