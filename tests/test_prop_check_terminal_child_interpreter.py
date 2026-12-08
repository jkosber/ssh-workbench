"""The terminal fixture starts each local child with the interpreter of the
environment that runs the check, so the child imports this Workbench, while
the SSH command the app builds still names the resolved interpreter."""

import functools
import subprocess
import sys
from pathlib import Path

import check_terminal
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import ssh_workbench
from ssh_workbench.config import Machine

# The fixture aliases that reach a local child; the other three fail before it.
CHILD_ALIASES = (
    "fixture-zero",
    "fixture-seven",
    "fixture-interrupt",
    "fixture-continue",
)
SCRIPT = str(Path(check_terminal.__file__).resolve())
# Taken before any test replaces subprocess.run.
START = subprocess.run
PROBE = "import sys, ssh_workbench; print(ssh_workbench.__file__); print(sys.prefix)"


@functools.cache
def environment(interpreter: str) -> tuple[int, str]:
    """The exit status, the Workbench file and the prefix an interpreter reports."""
    result = START(
        [interpreter, "-c", PROBE],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result.returncode, result.stdout


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=40 if GATE else settings.default.max_examples)
@given(
    alias=st.sampled_from(CHILD_ALIASES),
    status=st.integers(min_value=-255, max_value=255),
)
def test_every_child_runs_in_the_environment_of_the_check(
    alias: str, status: int
) -> None:
    started: list[tuple[list[str], dict[str, object]]] = []

    def record(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        started.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, status)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(check_terminal, "RUN_CHILD", record)
        returned = check_terminal.launch_fixture(Machine(alias, alias, alias=alias))

    assert returned == status
    assert len(started) == 1
    argv, kwargs = started[0]
    assert argv[1:] == [SCRIPT, "--child", alias]
    assert kwargs == {
        "shell": False,
        "check": False,
        "stdin": None,
        "stdout": None,
        "stderr": None,
    }
    assert environment(argv[0]) == (0, f"{ssh_workbench.__file__}\n{sys.prefix}\n")
