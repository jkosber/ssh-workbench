"""Exhaustive checks of app.py's action invariants, too large for the suite.

Run: uv run --locked --with crosshair-tool --with z3-solver python
scripts/proofs/app_actions.py

Prints one line per invariant (PROVED, BOUNDED or REFUTED, the name, the
scope) and exits 1 when any is refuted. The model code lives in
tests/test_inv_app_actions.py, so the suite and this script check the same
properties. Fictional data in temporary folders only; nothing is launched.
"""

import importlib.util
import os
import sys
import tempfile
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINK_DEPTH = 6


def load_model():
    # Keep the run away from the real user files and SSH folder.
    scratch = Path(tempfile.mkdtemp(prefix="app-actions-proof-"))
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        os.environ[name] = str(scratch)
    os.environ["SSH_WORKBENCH_SSH_DIR"] = str(scratch / "ssh")
    sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "scripts")]
    path = ROOT / "tests" / "test_inv_app_actions.py"
    spec = importlib.util.spec_from_file_location("inv_app_actions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    model = load_model()
    lines: list[tuple[str, str, str]] = []

    states = list(model.browser_states())
    broken = [state for state in states if model.availability_violations(state)]
    lines.append(
        (
            "REFUTED" if broken else "PROVED",
            "availability-table",
            f"all {len(states)} browser states (31 machine layouts x 9 flags)",
        )
    )

    acted: set[str] = set()
    with model.stand_in_screens():
        bypassed = [state for state in states if model.bypasses(state, acted)]
    vacuous = acted != set(model.GUARDED)
    lines.append(
        (
            "REFUTED" if bypassed or vacuous else "PROVED",
            "actions-respect-availability",
            f"10 actions x all {len(states)} browser states",
        )
    )

    cases = list(model.lookup_states())
    stale = [case for case in cases if model.lookup_violations(*case)]
    lines.append(
        (
            "REFUTED" if stale else "PROVED",
            "latest-lookup-only",
            f"all {len(cases)} lookup answers x browser states",
        )
    )

    failures: list[list[str]] = []

    def run(choose) -> None:
        problems = model.key_setup_violations(choose)
        if problems:
            failures.append(problems)

    paths = model.explore(run)
    lines.append(
        (
            "REFUTED" if failures else "PROVED",
            "key-handoff-order-errors-save",
            f"all {paths} paths: 3 machine shapes, plan flags, 10 outcome classes "
            "per step, Ctrl+C at 5 points, save ok/failed",
        )
    )

    cases = list(model.save_cases(3))
    run_state = model.SimpleNamespace()
    with model.save_boundaries(run_state):
        wrong = [case for case in cases if model.save_violations(run_state, case)]
    lines.append(
        (
            "REFUTED" if wrong else "PROVED",
            "saves-change-only-the-chosen-machine",
            f"all {len(cases)} A/E/U/X cases: every order of 1-3 of 3 machines x "
            "selection x every reload of 0-3 x 3 new ids x 3 save outcomes",
        )
    )

    link_failures: list[list[str]] = []

    def link_run(choose) -> None:
        problems = model.link_violations(choose, LINK_DEPTH)
        if problems:
            link_failures.append(problems)

    link_paths = model.explore(link_run)
    lines.append(
        (
            "REFUTED" if link_failures else "BOUNDED",
            "one-link-request-off-the-ui-thread",
            f"all {link_paths} sequences of {LINK_DEPTH} events (O x 3 machines, "
            "picker answers, thread runs, deliveries, unmount) x every outcome",
        )
    )

    values = [
        list(chosen)
        for size in range(3)
        for chosen in combinations(model.IDENTITY_VALUES, size)
    ]
    entries = sorted(model.ENTRIES)
    checked = 0
    choice_problems: list[str] = []
    for mask in range(2 ** len(entries)):
        names = [name for bit, name in enumerate(entries) if mask >> bit & 1]
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / ".ssh"
            model.fill_folder(folder, names)
            targets = [None]
            for listed in values:
                for only in (False, True):
                    targets.append(
                        model.AliasTarget(
                            "box.example", 22, False, "", tuple(listed), only
                        )
                    )
            for machine in model.key_machines(folder):
                for target in targets:
                    checked += 1
                    problems = model.key_choice_violations(folder, machine, target)
                    if problems and len(choice_problems) < 3:
                        choice_problems.append(f"{names} {target}: {problems}")
    lines.append(
        (
            "REFUTED" if choice_problems else "BOUNDED",
            "key-choices-pub-only-no-create-over-file",
            f"{checked} cases: every subset of {len(entries)} regular folder "
            f"entries x {len(values)} identity lists (<=2 of "
            f"{len(model.IDENTITY_VALUES)}) x 3 target kinds x 3 machines",
        )
    )

    dangling = []
    for name in (model.NEW, f"{model.NEW}.pub"):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / ".ssh"
            folder.mkdir()
            os.symlink(Path(temporary) / "elsewhere" / name, folder / name)
            machine = model.key_machines(folder)[1]
            if model.key_choice_violations(folder, machine, None):
                dangling.append(name)
    lines.append(
        (
            "REFUTED" if dangling else "BOUNDED",
            "create-never-over-an-existing-name",
            (
                f"a dangling symbolic link named {' or '.join(dangling)} still gets "
                "Create"
                if dangling
                else f"{model.NEW} and {model.NEW}.pub, each a dangling symbolic link"
            ),
        )
    )

    for verdict, name, scope in lines:
        print(f"{verdict} {name}: {scope}")
    for problems in (failures[:3], choice_problems, link_failures[:3]):
        for problem in problems:
            print(f"  counterexample: {problem}")
    return 1 if any(verdict == "REFUTED" for verdict, _, _ in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
