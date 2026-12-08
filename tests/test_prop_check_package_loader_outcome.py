"""Properties of the loader child's outcome in scripts/check_package.py.

Every child is replaced at subprocess.run by a stand-in that answers as the real
uv, CLI and package_smoke.py children do, from a fictional checkout that holds a
copy of the script, a pyproject and an empty wheel. The loader child returns a
drawn exit status, stdout and stderr; like subprocess.run, the stand-in raises
CalledProcessError for a non-zero status when the script passes check=True and
writes a stream the script does not capture to the parent's own. Nothing is
built, installed or run. Each example makes its own temporary folders.
"""

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
CHECK_PACKAGE = ROOT / "scripts" / "check_package.py"
VERSION = "0.0.1"
UV = "fictional-uv"
CLI = "ssh-workbench"
SMOKE = "package_smoke.py"
PREFIX = "Installed wheel loader check failed"
CLI_STDOUT = {
    "--help": "usage: ssh-workbench [-h] [--version] [--config PATH]\n",
    "--version": f"ssh-workbench {VERSION}\n",
}
SMOKE_STDOUT = {
    "quit": "Blocked opener: quit completed\n",
    "save": "Saved machine file: created and loaded back\n",
}
SMOKE_CHILDREN = [
    ("loader",),
    ("app",),
    ("quit", "q"),
    ("quit", "ctrl+q"),
    ("save",),
]
# Exit statuses as subprocess reports them: negative for a signal on POSIX,
# up to 32 bits on Windows.
STATUSES = st.integers(min_value=-(2**31), max_value=2**32 - 1)

type Run = Callable[..., subprocess.CompletedProcess[str]]
type Outcome = tuple[int, str, str]


def load_check_package(folder: Path, patches: pytest.MonkeyPatch) -> ModuleType:
    """Load a copy of the script from a fictional checkout with a built wheel."""
    checkout = folder / "checkout"
    (checkout / "scripts").mkdir(parents=True)
    (checkout / "dist").mkdir()
    (checkout / "pyproject.toml").write_text(
        f'[project]\nname = "ssh-workbench"\nversion = "{VERSION}"\n', "utf-8"
    )
    (checkout / "dist" / f"ssh_workbench-{VERSION}-py3-none-any.whl").write_bytes(b"")
    script = checkout / "scripts" / "check_package.py"
    shutil.copyfile(CHECK_PACKAGE, script)
    # The script's temporary folder is made with tempfile, so it lands here.
    temporary = folder / "temporary"
    temporary.mkdir()
    patches.setattr(tempfile, "tempdir", str(temporary))
    patches.setattr(shutil, "which", lambda name: UV if name == "uv" else None)
    spec = importlib.util.spec_from_file_location(
        "check_package_loader_outcome_under_test", script
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stand_in(children: list[tuple[str, ...]], loader: Outcome) -> Run:
    """Answer every child as a passing check expects; the loader child
    answers with `loader`: its exit status, stdout and stderr."""

    def run(
        command: Sequence[object], **options: object
    ) -> subprocess.CompletedProcess[str]:
        words = [str(word) for word in command]
        returncode, stdout, error = 0, "", ""
        if words[0] == UV:
            pass
        elif Path(words[0]).stem == CLI:
            if words[1:] == ["--help"] or words[1:] == ["--version"]:
                stdout = CLI_STDOUT[words[1]]
            elif words[1] == "--config":
                returncode = 2
                error = "ssh-workbench: configuration: file not found\n"
            else:
                pytest.fail(f"Unexpected CLI child: {words[1:]}")
        elif len(words) > 4 and Path(words[2]).name == SMOKE:
            child = tuple(words[4:])
            children.append(child)
            if child == ("loader",):
                returncode, stdout, error = loader
            else:
                stdout = SMOKE_STDOUT.get(words[4], "")
        else:
            pytest.fail(f"Unexpected child: {words}")
        captured = options.get("capture_output") is True
        out = stdout if captured or options.get("stdout") == subprocess.PIPE else None
        err = error if captured or options.get("stderr") == subprocess.PIPE else None
        # A stream the script neither captures nor redirects is its own.
        if out is None and options.get("stdout") is None:
            sys.stdout.write(stdout)
        if err is None and options.get("stderr") is None:
            sys.stderr.write(error)
        if options.get("check") and returncode:
            raise subprocess.CalledProcessError(returncode, command, out, err)
        return subprocess.CompletedProcess(command, returncode, out, err)

    return run


def run_check(loader: Outcome) -> tuple[BaseException | None, list[tuple[str, ...]]]:
    """Run main() once with the loader child answering `loader`; return what it
    raised, if anything, and the package_smoke.py children it started."""
    children: list[tuple[str, ...]] = []
    with (
        tempfile.TemporaryDirectory(prefix="prop-check-package-") as directory,
        pytest.MonkeyPatch.context() as patches,
    ):
        check_package = load_check_package(Path(directory), patches)
        patches.setattr(subprocess, "run", stand_in(children, loader))
        try:
            check_package.main()
        except (SystemExit, Exception) as raised:
            return raised, children
    return None, children


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=25 if GATE else settings.default.max_examples)
@given(stdout=st.text(), stderr=st.text())
def test_a_loader_child_that_exits_0_fails_the_check_exactly_when_it_writes_to_stderr(
    stdout: str, stderr: str
) -> None:
    raised, children = run_check((0, stdout, stderr))

    if stderr == "":
        # A quiet loader child passes, whatever it prints on stdout.
        assert raised is None, repr(raised)
        assert children == SMOKE_CHILDREN
        return
    # Any text at all on stderr ends the check at the loader, with that text
    # in the message.
    assert raised is not None, "the check passed"
    assert isinstance(raised, SystemExit), repr(raised)
    message = str(raised.code)
    assert message.startswith(PREFIX), message
    assert stderr in message, message
    assert children == [("loader",)]


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=25 if GATE else settings.default.max_examples)
@given(
    status=STATUSES.filter(lambda status: status != 0),
    stdout=st.text(),
    stderr=st.text(),
)
def test_a_loader_child_that_exits_non_zero_ends_the_check_with_its_message(
    status: int, stdout: str, stderr: str
) -> None:
    raised, children = run_check((status, stdout, stderr))

    # The check's own message, not a CalledProcessError traceback.
    assert isinstance(raised, SystemExit), repr(raised)
    message = str(raised.code)
    assert message.startswith(PREFIX), message
    assert stderr in message, message
    assert children == [("loader",)]


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=25 if GATE else settings.default.max_examples)
@given(
    status=STATUSES.filter(lambda status: status != 0),
    stdout=st.text(),
    stderr=st.text(),
)
def test_a_failed_loader_child_s_message_names_its_exit_status(
    status: int, stdout: str, stderr: str
) -> None:
    raised, _ = run_check((status, stdout, stderr))

    assert isinstance(raised, SystemExit), repr(raised)
    message = str(raised.code)
    # The status shows why a child that wrote nothing to stderr failed.
    assert message.startswith(f"{PREFIX} (exit status {status}):"), message
    assert message.endswith(stderr), message
