"""Bounded check of the app's status-round invariants over every schedule.

Runs the harness of tests/test_inv_app_rounds.py on every schedule up to DEPTH
steps for two fixed fictional scenarios: at each step any held thread may
finish, R may be pressed, a timer round may fire, a save may come, the next
thread start may fail, or the app may quit. Each schedule then lets every held
thread finish and checks that nothing is left checking.

    uv run --locked --with crosshair-tool --with z3-solver \
        python scripts/proofs/app_rounds.py

Prints one line per invariant and exits 1 if any schedule breaks one. Every
file is in a temporary folder; the checker is fake and nothing reaches SSH.
"""

import asyncio
import importlib.util
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPTH = int(os.environ.get("APP_ROUNDS_DEPTH", "3"))


def load_harness():
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
    path = ROOT / "tests" / "test_inv_app_rounds.py"
    spec = importlib.util.spec_from_file_location("inv_app_rounds", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scenarios(h):
    alpha = h.AliasRecord("192.0.2.10", "dev", 22)
    renamed = h.Scenario(
        machines=(
            h.machine("m0", "alpha-host", 0),
            h.machine("m1", None, 1),
            h.machine("m2", "beta-host", 2),
        ),
        hosts=("beta-host", "delta-host"),
        state=h.AliasMemory(("alpha-host", "beta-host"), {"alpha-host": alpha}, {}),
        targets={"beta-host": h.TARGETS[2], "delta-host": h.TARGETS[1]},
        steps=(),
    )
    shared = h.Scenario(
        machines=(
            h.machine("m0", "alpha-host", 0),
            h.machine("m1", "alpha-host", 1),
            h.machine("m2", None, 2),
        ),
        hosts=("alpha-host",),
        state=None,
        targets={"alpha-host": h.TARGETS[1]},
        steps=(),
    )
    # renamed: a form save keeps the vanished alias; shared: a save gives the
    # direct machine the alias under review.
    return {
        "renamed": (renamed, ("save", 0, 0, None)),
        "shared": (shared, ("save", 1, 2, "alpha-host")),
    }


async def explore(h, scenario, save, violations, counts) -> None:
    async def run(steps):
        scenario.steps = tuple(steps)
        harness = await h.run_schedule(scenario)
        counts["schedules"] += 1
        for name, detail in harness.violations:
            violations[name].append((tuple(steps), detail))
        return harness

    stack = [()]
    while stack:
        prefix = stack.pop()
        harness = await run(prefix)
        await run((*prefix, ("quit",)))
        if len(prefix) == DEPTH:
            continue
        children = [("run", index) for index in range(harness.pending_after_steps)]
        children += [("refresh",), ("timer",), save]
        if not prefix or prefix[-1] != ("fail",):
            children.append(("fail",))
        stack.extend((*prefix, child) for child in children)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="inv-app-rounds-env-") as folder:
        for name in ("APPDATA", "XDG_CONFIG_HOME"):
            os.environ[name] = folder
        os.environ["SSH_WORKBENCH_SSH_DIR"] = str(Path(folder) / "ssh")
        h = load_harness()
        violations = defaultdict(list)
        counts = defaultdict(int)
        for name, (scenario, save) in scenarios(h).items():
            asyncio.run(explore(h, scenario, save, violations, counts))
    scope = (
        f"every schedule of at most {DEPTH} steps, each also ending in quit, "
        f"over the 'renamed' and 'shared' scenarios: {counts['schedules']} runs"
    )
    refuted = False
    for name in h.INVARIANTS:
        if violations[name]:
            refuted = True
            steps, detail = violations[name][0]
            print(f"REFUTED {name}: {detail} after {list(steps)}")
        else:
            print(f"BOUNDED {name}: {scope}")
    return 1 if refuted else 0


if __name__ == "__main__":
    sys.exit(main())
