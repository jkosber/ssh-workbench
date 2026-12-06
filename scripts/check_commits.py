"""Check a range of commits against the commit rules in docs/workflow.md.

Run ``python scripts/check_commits.py <range>``, such as origin/main..HEAD. It
prints one line per violation and exits 1 if there is any, 2 on a usage or Git
error. Merge commits are not checked. For each other commit:

- the subject starts with a prefix the history uses;
- the message has no Co-Authored-By and no "Generated with" line;
- the commit does not change files under both src/ and tests/: tests and code
  go in separate commits.
"""

import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass

PREFIXES = (
    "test:",
    "fix:",
    "feat:",
    "docs:",
    "release:",
    "ci:",
    "build:",
    "refactor:",
    "chore:",
)
CO_AUTHOR = re.compile(r"^\s*co-authored-by\s*:", re.IGNORECASE | re.MULTILINE)
GENERATED = re.compile(r"^\W*generated with\b", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Commit:
    sha: str
    message: str
    paths: tuple[str, ...]


def subject_violations(subject: str) -> list[str]:
    if subject.startswith(PREFIXES):
        return []
    names = ", ".join(PREFIXES[:-1]) + " or " + PREFIXES[-1]
    return [f"subject does not start with {names}"]


def message_violations(message: str) -> list[str]:
    found = []
    if CO_AUTHOR.search(message):
        found.append("message has a Co-Authored-By line")
    if GENERATED.search(message):
        found.append("message has a Generated with line")
    return found


def path_violations(paths: Sequence[str]) -> list[str]:
    sides = {path.split("/", 1)[0] for path in paths} & {"src", "tests"}
    if sides == {"src", "tests"}:
        return ["changes files under both src/ and tests/"]
    return []


def commit_violations(commit: Commit) -> list[str]:
    subject = commit.message.split("\n", 1)[0]
    problems = [
        *subject_violations(subject),
        *message_violations(commit.message),
        *path_violations(commit.paths),
    ]
    return [f"{commit.sha[:12]} {subject}: {problem}" for problem in problems]


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


def read_commits(revision_range: str) -> list[Commit]:
    """The range's non-merge commits, oldest first."""
    listed = git(
        "rev-list", "--no-merges", "--reverse", "--end-of-options", revision_range
    )
    commits = []
    for sha in listed.split():
        message = git("show", "--no-patch", "--format=%B", sha)
        changed = git(
            "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", sha
        )
        commits.append(Commit(sha, message, tuple(filter(None, changed.split("\0")))))
    return commits


def main(argv: Sequence[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else list(argv)
    if len(arguments) != 1 or arguments[0].startswith("-"):
        print(
            "usage: check_commits.py <range>, such as origin/main..HEAD",
            file=sys.stderr,
        )
        return 2
    try:
        commits = read_commits(arguments[0])
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        print(f"check_commits.py: git failed: {detail.strip()}", file=sys.stderr)
        return 2
    problems = [line for commit in commits for line in commit_violations(commit)]
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
