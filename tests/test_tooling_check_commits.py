"""scripts/check_commits.py: the commit rules of docs/workflow.md.

The rule functions take subjects, messages and file lists, so the seeded
violations need no Git. One test applies the script to this branch's own
commits when a local main exists and HEAD is ahead of it.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import check_commits
import pytest
from check_commits import (
    Commit,
    commit_violations,
    message_violations,
    path_violations,
    subject_violations,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_commits.py"


@pytest.mark.parametrize(
    "prefix",
    [
        "test:",
        "fix:",
        "feat:",
        "docs:",
        "release:",
        "ci:",
        "build:",
        "refactor:",
        "chore:",
    ],
)
def test_each_prefix_in_use_is_accepted(prefix: str) -> None:
    assert subject_violations(f"{prefix} a change") == []


@pytest.mark.parametrize(
    "subject",
    ["update stuff", "Fix: the form", "feat the picker", "wip: x", "", "docs : x"],
)
def test_a_subject_without_a_prefix_is_reported(subject: str) -> None:
    assert subject_violations(subject) == [
        "subject does not start with test:, fix:, feat:, docs:, release:, ci:,"
        " build:, refactor: or chore:"
    ]


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("Co-Authored-By: Someone <someone@example.com>", "a Co-Authored-By line"),
        ("co-authored-by: Someone <someone@example.com>", "a Co-Authored-By line"),
        ("  Co-authored-by : Someone", "a Co-Authored-By line"),
        ("Generated with a tool", "a Generated with line"),
        (
            "\N{ROBOT FACE} Generated with [a tool](https://example.com)",
            "a Generated with line",
        ),
    ],
)
def test_an_attribution_line_is_reported(line: str, problem: str) -> None:
    message = f"fix: the form\n\nBody text.\n\n{line}\n"
    assert message_violations(message) == [f"message has {problem}"]


def test_attribution_words_inside_a_line_are_not_reported() -> None:
    message = (
        "docs: say the export is generated with the loader's predicates\n\n"
        "The table names who co-authored-by convention signs nothing.\n"
    )
    assert message_violations(message) == []


@pytest.mark.parametrize(
    "paths",
    [
        ["src/ssh_workbench/app.py", "tests/test_app.py"],
        ["tests/test_app.py", "docs/guide.md", "src/ssh_workbench/forms.py"],
    ],
)
def test_a_commit_changing_src_and_tests_is_reported(paths: list[str]) -> None:
    assert path_violations(paths) == ["changes files under both src/ and tests/"]


@pytest.mark.parametrize(
    "paths",
    [
        ["src/ssh_workbench/app.py", "CHANGELOG.md"],
        ["tests/test_app.py", "scripts/check_links.py"],
        ["docs/src/x.md", "docs/tests/y.md"],
        [],
    ],
)
def test_a_commit_on_one_side_is_accepted(paths: list[str]) -> None:
    assert path_violations(paths) == []


def test_commit_violations_name_the_commit_and_each_problem() -> None:
    commit = Commit(
        "0123456789abcdef",
        "update the form\n\nCo-Authored-By: Someone <someone@example.com>\n",
        ("src/ssh_workbench/forms.py", "tests/test_forms.py"),
    )
    assert commit_violations(commit) == [
        "0123456789ab update the form: subject does not start with test:, fix:,"
        " feat:, docs:, release:, ci:, build:, refactor: or chore:",
        "0123456789ab update the form: message has a Co-Authored-By line",
        "0123456789ab update the form: changes files under both src/ and tests/",
    ]
    clean = Commit("0123456789abcdef", "fix: the form\n", ("src/x.py",))
    assert commit_violations(clean) == []


def test_main_prints_each_violation_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ranges = []

    def read_commits(revision_range: str) -> list[Commit]:
        ranges.append(revision_range)
        return [
            Commit("a" * 40, "fix: the form\n", ("src/x.py",)),
            Commit("b" * 40, "tidy\n", ("docs/x.md",)),
        ]

    monkeypatch.setattr(check_commits, "read_commits", read_commits)
    assert check_commits.main(["origin/main..HEAD"]) == 1
    assert ranges == ["origin/main..HEAD"]
    assert capsys.readouterr().out == (
        "bbbbbbbbbbbb tidy: subject does not start with test:, fix:, feat:,"
        " docs:, release:, ci:, build:, refactor: or chore:\n"
    )


def test_main_passes_a_clean_range(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        check_commits,
        "read_commits",
        lambda revision_range: [Commit("a" * 40, "docs: x\n", ("README.md",))],
    )
    assert check_commits.main(["origin/main..HEAD"]) == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("arguments", [[], ["a..b", "c..d"], ["--output=x"]])
def test_main_needs_one_range(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert check_commits.main(arguments) == 2
    assert capsys.readouterr().err.startswith("usage: check_commits.py <range>")


def test_branch_commits_follow_the_commit_rules() -> None:
    # Checks main..HEAD when Git, a local main and commits ahead of it exist.
    # A shallow CI checkout or a tree without .git has nothing to check here;
    # CI's commits job checks pull requests instead.
    git = shutil.which("git")
    if git is None:
        return
    ahead = subprocess.run(
        [git, "rev-list", "--count", "refs/heads/main..HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if ahead.returncode != 0 or ahead.stdout.strip() == "0":
        return
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "refs/heads/main..HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
