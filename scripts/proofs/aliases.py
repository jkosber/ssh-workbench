"""Bounded and exhaustive checks of src/ssh_workbench/aliases.py.

Run from the repository root:

    uv run --locked --with crosshair-tool --with z3-solver \\
        python scripts/proofs/aliases.py

Prints one line per invariant (PROVED, BOUNDED or REFUTED, the name, the
scope) and exits 1 if any is refuted. Fictional names and computers only; no
file is written. CrossHair could not confirm state_path within 60 s ("Not
confirmed": regular expressions over symbolic strings), so these are
enumerations.
"""

import itertools
import re
import sys
from collections import Counter
from pathlib import PurePosixPath

from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    parse_state,
    review,
    state_path,
)
from ssh_workbench.status import AliasTarget

MACHINE = PurePosixPath("/work/sync/machines.toml")
ALLOWED = re.compile(r"[A-Za-z0-9._-]+")
# Letters, a digit, the three kept marks, both separators, a space, NUL, a
# drive colon, a non-ASCII letter and a lone surrogate.
ALPHABET = [
    "a",
    "Z",
    "0",
    ".",
    "_",
    "-",
    "/",
    "\\",
    " ",
    "\x00",
    ":",
    "\u00e9",
    "\udc80",
]
results: list[tuple[str, str, str]] = []


def strings(alphabet: list[str], longest: int):
    for length in range(longest + 1):
        for letters in itertools.product(alphabet, repeat=length):
            yield "".join(letters)


def confined(computer: str) -> bool:
    path = state_path(MACHINE, computer)
    middle = path.name[len("machines.state.") : -len(".json")]
    return (
        path.parent == MACHINE.parent
        and path.name == f"machines.state.{middle}.json"
        and ALLOWED.fullmatch(middle) is not None
        and path.name not in {"machines.toml", "machines.toml.bak"}
    )


def check_state_path_confined() -> None:
    code_points = (chr(point) for point in range(0x110000))
    single = all(confined(text) for text in code_points)
    short = all(confined(text) for text in strings(ALPHABET, 3))
    verdict = "BOUNDED" if single and short and confined("") else "REFUTED"
    results.append(
        (
            verdict,
            "state_path_confined",
            "every computer of 1 code point (all 0x110000), the empty one, and"
            f" every string of length <= 3 over {len(ALPHABET)} characters",
        )
    )


def check_shared_state_path_reads_as_none() -> None:
    """Two computers may share a state file name (an empty platform.node() and
    "computer", or names that differ only in replaced characters). What one
    reads from the file the other wrote is no state, and its own write reads
    back."""
    memory = AliasMemory(
        ("old-host",),
        {"old-host": AliasRecord("192.0.2.10", "dev", 22)},
        {"gone-host": ("old-host",)},
    )
    sharing: dict[str, list[str]] = {}
    for computer in itertools.chain(["computer"], strings(ALPHABET, 2)):
        sharing.setdefault(state_path(MACHINE, computer).name, []).append(computer)
    groups = [group for group in sharing.values() if len(group) > 1]
    pairs = [(w, r) for group in groups for w in group for r in group if w != r]
    holds = all(
        parse_state(format_state(memory, writer), reader) is None
        and parse_state(format_state(memory, reader), reader) == memory
        for writer, reader in pairs
    )
    results.append(
        (
            "BOUNDED" if holds else "REFUTED",
            "shared_state_path_reads_as_none",
            f"every ordered pair of computers that share a state file name among"
            f' "computer" and every string of length <= 2 over {len(ALPHABET)}'
            f" characters ({len(groups)} shared names, {len(pairs)} pairs)",
        )
    )


def check_computer_isolation() -> None:
    memory = AliasMemory(
        ("old-host",),
        {"old-host": AliasRecord("192.0.2.10", "dev", 22)},
        {"gone-host": ("old-host",)},
    )
    names = list(strings(ALPHABET, 2))
    texts = {writer: format_state(memory, writer) for writer in names}
    holds = all(
        (parse_state(texts[writer], reader) == memory) == (writer == reader)
        and (parse_state(texts[writer], reader) is None) == (writer != reader)
        for writer in names
        for reader in names
    )
    results.append(
        (
            "BOUNDED" if holds else "REFUTED",
            "state_is_per_computer",
            f"every writer and reader computer of length <= 2 over"
            f" {len(ALPHABET)} characters ({len(names) ** 2} pairs)",
        )
    )


U = ("a-host", "b-host", "c-host")
R1 = AliasRecord("192.0.2.10", "dev", 22)
# R2 differs from R1 in the host only; T3 and T4 miss R1 by the user, the port.
R2 = AliasRecord("192.0.2.20", "dev", 22)
T1 = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
T2 = AliasTarget("192.0.2.20", 22, proxied=False, user="dev")
T3 = AliasTarget("192.0.2.10", 22, proxied=False, user="ops")
T4 = AliasTarget("192.0.2.10", 2222, proxied=False, user="dev")
ANSWERS = [None, T1, T2, T3, T4]


def subsets(items) -> list[tuple[str, ...]]:
    return [
        tuple(item for item, keep in zip(items, mask, strict=True) if keep)
        for mask in itertools.product([False, True], repeat=len(items))
    ]


def documented_review(memory, aliases, names, targets):
    """The rename review's rule, written apart from aliases.py."""
    used = list(dict.fromkeys(aliases))
    if memory is None:
        return {}, set(), {}, AliasMemory(tuple(names), {}, {})
    kept = {a: r for a, r in memory.records.items() if a in used}
    baselines = {a: b for a, b in memory.baselines.items() if a in used}
    missing = [a for a in used if a not in names and a in kept]
    for alias in used:
        if alias in names:
            baselines.pop(alias, None)
        elif alias in missing:
            baselines.setdefault(alias, memory.host_names)
    asked = {n for a in missing for n in names if n not in baselines[a]}
    single = {}
    for alias in missing:
        record = kept[alias]
        found = [
            n
            for n in names
            if n not in baselines[alias]
            and targets.get(n) is not None
            and (targets[n].host, targets[n].user, targets[n].port)
            == (record.host, record.user, record.port)
        ]
        single[alias] = found[0] if len(found) == 1 else None
    taken = Counter(n for n in single.values() if n is not None)
    offers = {
        a: n if n is not None and taken[n] == 1 else None for a, n in single.items()
    }
    resolved = {n: targets.get(n) for n in asked}
    return offers, asked, resolved, AliasMemory(tuple(names), kept, baselines)


def memories():
    yield None
    for host_names in subsets(U):
        for marks in itertools.product([None, R1, R2], repeat=len(U)):
            records = {a: r for a, r in zip(U, marks, strict=True) if r is not None}
            # A baseline holding its own alias acts as one without it: a
            # missing alias is never listed.
            choices = [
                [None, *subsets(tuple(n for n in U if n != alias))]
                if alias in records
                else [None]
                for alias in U
            ]
            for picked in itertools.product(*choices):
                baselines = {
                    a: b for a, b in zip(U, picked, strict=True) if b is not None
                }
                yield AliasMemory(host_names, records, baselines)


def name_targets():
    for names in subsets(U):
        for answers in itertools.product(ANSWERS, repeat=len(names)):
            yield names, dict(zip(names, answers, strict=True))


def check_review() -> None:
    cases = 0
    failures: list[str] = []
    pairs = list(name_targets())
    for memory in memories():
        for names, targets in pairs:
            cases += 1
            before = memory and AliasMemory(
                memory.host_names, dict(memory.records), dict(memory.baselines)
            )
            calls: list[str] = []

            def resolve(name: str, calls=calls, targets=targets):
                calls.append(name)
                return targets.get(name)

            result = review(memory, list(U), list(names), resolve)
            offers, asked, resolved, kept = documented_review(memory, U, names, targets)
            checks = {
                "review_follows_the_documented_rule": (
                    result.missing == offers and result.memory == kept
                ),
                "review_resolves_only_candidate_names_once": (
                    sorted(calls) == sorted(asked) and result.resolved == resolved
                ),
                "review_never_changes_its_input": memory == before,
            }
            again = review(result.memory, list(U), list(names), targets.get)
            checks["review_is_idempotent"] = (
                again.missing,
                again.memory,
                again.resolved,
            ) == (result.missing, result.memory, result.resolved)
            for name, holds in checks.items():
                if not holds and len(failures) < 5:
                    failures.append(f"{name}: {memory!r} {names!r} {targets!r}")
    scope = (
        f"{cases} cases: machine aliases {U}, Host names every subset, memory"
        " None or host_names any subset, records in {none, R1, R2}, baselines"
        " none or any subset of the other names, ssh -G in {None, T1, T2, T3, T4}"
    )
    for name in (
        "review_follows_the_documented_rule",
        "review_resolves_only_candidate_names_once",
        "review_never_changes_its_input",
        "review_is_idempotent",
    ):
        bad = [line for line in failures if line.startswith(name)]
        results.append(
            ("REFUTED" if bad else "BOUNDED", name, bad[0] if bad else scope)
        )


def check_remember_and_forget() -> None:
    cases = 0
    holds = True
    for host_names in subsets(U):
        for marks in itertools.product([None, R1], repeat=len(U)):
            records = {a: r for a, r in zip(U, marks, strict=True) if r is not None}
            for picked in itertools.product([None, (), ("b-host",)], repeat=len(U)):
                baselines = {
                    a: b for a, b in zip(U, picked, strict=True) if b is not None
                }
                for alias in (*U, "d-host"):
                    cases += 1
                    memory = AliasMemory(host_names, dict(records), dict(baselines))
                    memory.remember(alias, T2)
                    expected = dict(records)
                    if alias in host_names:
                        expected[alias] = R2
                    holds &= memory == AliasMemory(host_names, expected, baselines)
                    memory = AliasMemory(host_names, dict(records), dict(baselines))
                    memory.forget(alias)
                    holds &= memory == AliasMemory(
                        host_names,
                        {a: r for a, r in records.items() if a != alias},
                        {a: b for a, b in baselines.items() if a != alias},
                    )
    results.append(
        (
            "BOUNDED" if holds else "REFUTED",
            "remember_only_listed_forget_only_one",
            f"{cases} cases: host_names any subset of {U}, records in {{none, R1}},"
            " baselines in {none, (), (b-host,)}, alias in U or d-host",
        )
    )


def main() -> int:
    check_state_path_confined()
    check_shared_state_path_reads_as_none()
    check_computer_isolation()
    check_remember_and_forget()
    check_review()
    for verdict, name, scope in results:
        print(f"{verdict} {name}: {scope}")
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
