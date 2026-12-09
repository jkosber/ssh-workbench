import ast
import difflib
import importlib
import re
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest
from external_boundaries import EXTERNAL_BOUNDARIES, WINDOWS_OPENER

from ssh_workbench.sshconfig import ssh_folder

ROOT = Path(__file__).resolve().parents[1]


def test_suite_never_points_at_the_real_ssh_folder(empty_user_config: Path) -> None:
    assert ssh_folder() == empty_user_config / "ssh"
    assert ssh_folder() != Path.home() / ".ssh"


def test_shared_boundaries_are_the_expected_entry_points() -> None:
    assert EXTERNAL_BOUNDARIES == (
        "socket.create_connection",
        "socket.getaddrinfo",
        "subprocess.Popen",
        "subprocess.run",
        "os.system",
        "webbrowser.open",
        "webbrowser.open_new",
        "webbrowser.open_new_tab",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
    )
    assert WINDOWS_OPENER == "os.startfile"


def test_no_external_actions_rejects_every_shared_boundary(
    no_external_actions: None,
) -> None:
    for name in (*EXTERNAL_BOUNDARIES, WINDOWS_OPENER):
        owner, attribute = name.rsplit(".", 1)
        module = importlib.import_module(owner)
        if not hasattr(module, attribute):
            assert name == WINDOWS_OPENER and sys.platform != "win32"
            continue
        with pytest.raises(pytest.fail.Exception, match="attempted an external action"):
            getattr(module, attribute)()


def test_package_check_keeps_python_out_of_strings() -> None:
    source = (ROOT / "scripts" / "check_package.py").read_text(encoding="utf-8")
    embedded = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                parsed = ast.parse(textwrap.dedent(node.value))
            except SyntaxError:
                continue
            if any(
                isinstance(child, ast.Import | ast.ImportFrom)
                for child in ast.walk(parsed)
            ):
                embedded.append(node.lineno)
    assert embedded == []


def test_package_check_precompiles_dependencies_but_not_the_wheel() -> None:
    # uv writes no .pyc files unless asked, so the first child to import
    # Textual compiled every dependency inside its 10 s timeout, which a cold
    # Windows runner exceeded (PR #23). The wheel stays uncompiled: compiling
    # hides a SyntaxWarning in Workbench's own code from the stderr checks.
    source = (ROOT / "scripts" / "check_package.py").read_text(encoding="utf-8")
    compiles = {"sync": set(), "install": set()}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.List):
            words = [
                item.value
                for item in node.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            ]
            if words[:2] in (["pip", "sync"], ["pip", "install"]):
                compiles[words[1]].add("--compile-bytecode" in words)
    assert compiles == {"sync": {True}, "install": {False}}


def test_package_check_fails_when_the_loader_child_writes_to_stderr() -> None:
    # The loader child is the first to import the modules --help does not
    # load, and it writes their bytecode, so a SyntaxWarning in one of them,
    # such as app, reaches only that child's stderr (PR #35).
    # Every loader call counts, and the exit status stays checked once the
    # child no longer raises for it.
    source = (ROOT / "scripts" / "check_package.py").read_text(encoding="utf-8")
    loaders = []
    for node in ast.walk(ast.parse(source)):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for statement, following in zip(body, [*body[1:], None], strict=True):
            call = getattr(statement, "value", None)
            if not (
                isinstance(call, ast.Call)
                and call.args
                and isinstance(call.args[0], ast.List)
                and any(
                    isinstance(item, ast.Constant) and item.value == "loader"
                    for item in call.args[0].elts
                )
            ):
                continue
            keywords = {
                keyword.arg: ast.unparse(keyword.value) for keyword in call.keywords
            }
            result = (
                ast.unparse(statement.targets[0])
                if isinstance(statement, ast.Assign)
                else None
            )
            parts = (
                {ast.unparse(part) for part in ast.walk(following.test)}
                if isinstance(following, ast.If)
                else set()
            )
            loaders.append(
                {
                    "stderr captured": keywords.get("capture_output") == "True"
                    or keywords.get("stderr") == "subprocess.PIPE",
                    "exit checked": keywords.get("check", "False") == "False"
                    and f"{result}.returncode" in parts,
                    "stderr checked": f"{result}.stderr" in parts
                    and isinstance(following.body[0], ast.Raise),
                }
            )
    assert loaders == [
        {"stderr captured": True, "exit checked": True, "stderr checked": True}
    ]


def test_ci_uv_pin_matches_build_backend_range() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requires = project["build-system"]["requires"]
    assert len(requires) == 1
    match = re.fullmatch(r"uv_build>=(\d+)\.(\d+)\.(\d+),<(\d+)\.(\d+)\.0", requires[0])
    assert match is not None, requires[0]
    major, minor, patch, upper_major, upper_minor = map(int, match.groups())
    assert (upper_major, upper_minor) == (major, minor + 1)
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    pins = re.findall(r'^\s+version: "([^"]+)"$', workflow, re.MULTILINE)
    assert pins == [f"{major}.{minor}.{patch}"]


def test_ci_runs_once_for_a_push_to_a_pull_request() -> None:
    # A branch push runs only as its pull request; `main` and version tags,
    # which the release checklist checks, run as pushes.
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lines = workflow.splitlines()
    assert "on:" in lines, "on: should list each event with its filters"
    # The block runs to the next top-level key; blank lines and comment lines
    # in it change no trigger.
    triggers = []
    for line in lines[lines.index("on:") + 1 :]:
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        if line.strip() and not line.lstrip().startswith("#"):
            triggers.append(line)
    expected = [
        "  push:",
        "    branches: [main]",
        '    tags: ["v*"]',
        "  pull_request:",
    ]
    assert triggers == expected, "on: differs (- expected, + found):\n" + "\n".join(
        difflib.ndiff(expected, triggers)
    )


def test_ci_runs_pytest_in_parallel() -> None:
    # The gate is the checks job's commands. The workers are asked for there and
    # not in addopts, so a single test and a mutmut run start none. Four is what
    # a hosted runner has CPUs for; one worker for each CPU of a larger machine
    # ran a test's timing budget out.
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = [line.strip() for line in workflow.splitlines() if "pytest" in line]
    assert steps == ["- run: uv run --locked pytest -n 4"]


def test_pytest_asyncio_fixture_loop_scope_is_set() -> None:
    # Unset, pytest-asyncio warns on every run, once more for each worker.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    options = project["tool"]["pytest"]["ini_options"]
    assert options.get("asyncio_default_fixture_loop_scope") == "function"
