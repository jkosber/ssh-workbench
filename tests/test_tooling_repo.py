"""Checks of the repository's files and docs.

Each rule is a function that takes text or paths and returns its violations as
strings naming the file and line. Each rule has two tests: the repository has
none, and a seeded violation is reported.
"""

import os
import posixpath
import re
import shutil
import subprocess
import tomllib
from collections.abc import Iterator
from datetime import date
from itertools import pairwise
from pathlib import Path
from urllib.parse import unquote

from ssh_workbench.config import ConfigError, load_machines

ROOT = Path(__file__).resolve().parents[1]
# Without Git, every file outside these folders counts as tracked.
UNTRACKED_FOLDERS = frozenset(
    {".git", ".venv", "venv", ".local", ".claude", "__pycache__", "build", "dist"}
    | {".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis", "mutants"}
)


def tracked_files() -> list[str]:
    """Paths, relative to the root, of the tracked files that exist."""
    git = shutil.which("git")
    names: list[str] = []
    if git is not None:
        result = subprocess.run(
            [git, "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=False,
            timeout=60,
        )
        if result.returncode == 0:
            names = [name for name in result.stdout.decode().split("\0") if name]
    if not names:
        for folder, subfolders, files in os.walk(ROOT):
            subfolders[:] = [
                name for name in subfolders if name not in UNTRACKED_FOLDERS
            ]
            base = Path(folder).relative_to(ROOT)
            names += [
                (base / name).as_posix()
                for name in files
                if name not in UNTRACKED_FOLDERS
            ]
    return sorted(name for name in names if (ROOT / name).is_file())


def text_files(names: list[str]) -> dict[str, str]:
    """The files among `names` that are text, with their text."""
    texts = {}
    for name in names:
        data = (ROOT / name).read_bytes()
        if b"\0" not in data:
            texts[name] = data.decode("utf-8", "replace")
    return texts


def project_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]["version"]


# 13. Home paths ------------------------------------------------------------

HOME_PATH = re.compile(
    r"(?<![\w.-])/(?:home|Users)/(?P<posix>[\w.-]+)"
    # A home folder under another folder, such as /var/home/<name>: a path
    # that starts after neither a word nor a URL's ":" or "/".
    r"|(?<![\w.:/-])(?:/[\w.-]+)+/(?:home|Users)/(?P<nested>[\w.-]+)"
    r"|\b[A-Za-z]:[\\/]+(?i:users)[\\/]+(?P<windows>[\w.-]+)"
)
# The fictional account names fixtures and docs use today.
FICTIONAL_HOMES = frozenset(
    {
        # tests/test_ssh.py and tests/test_machines.py.
        "dev",
        "Dev",
        # tests/test_config_root_key_path.py, test_keysetup_ui_foreign_key_path.py.
        "example",
        # docs/guide.md, a Windows path for the reader's own folder.
        "you",
        # CHANGELOG.md, an elided Windows path.
        "...",
    }
)


def home_path_violations(texts: dict[str, str]) -> list[str]:
    """Home folders of an account not on the fictional list."""
    found = []
    for file, text in texts.items():
        for number, line in enumerate(text.splitlines(), 1):
            for match in HOME_PATH.finditer(line):
                name = (
                    match.group("posix")
                    or match.group("nested")
                    or match.group("windows")
                )
                if name not in FICTIONAL_HOMES:
                    found.append(f"{file}:{number}: {match.group()}")
    return found


def test_tracked_files_hold_no_real_home_path() -> None:
    assert home_path_violations(text_files(tracked_files())) == []


def test_home_path_rule_reports_each_form() -> None:
    # Built from parts, so this file holds no home path itself.
    paths = [
        "/" + "home/jane/.ssh/config",
        "file:///" + "home/jane/notes.md",
        "/" + "Users/jane/Documents",
        "C:" + "\\" + "Users" + "\\" + "jane" + "\\" + ".ssh",
        "C:" + "\\\\" + "Users" + "\\\\" + "jane",
        "d:/" + "users/jane/x",
    ]
    texts = {"docs/x.md": "\n".join(paths)}
    found = home_path_violations(texts)
    assert [item.split(":", 2)[1] for item in found] == ["1", "2", "3", "4", "5", "6"]
    assert all("jane" in item for item in found)


def test_home_path_rule_reports_a_home_under_another_folder() -> None:
    # Built from parts, so this file holds no home path itself.
    paths = [
        "/" + "var/home/jane/.ssh/config",
        "see /" + "System/Volumes/Data/Users/jane/x",
        "/" + "var/home/dev/x",
        "https://example.com/var/home/jane/",
    ]
    assert home_path_violations({"docs/x.md": "\n".join(paths)}) == [
        "docs/x.md:1: /" + "var/home/jane",
        "docs/x.md:2: /" + "System/Volumes/Data/Users/jane",
    ]


def test_home_path_rule_accepts_fictional_names_and_urls() -> None:
    text = "/" + "home/dev/x\nC:" + "\\Users\\example\nhttps://example.com/home/jane/"
    assert home_path_violations({"x.md": text}) == []


# 14. Runtime dependency ----------------------------------------------------

DEPENDENCIES = ["textual>=8.2.8,<9"]
# The Textual version the terminal handoff was verified on.
VERIFIED_TEXTUAL = "8.2.8"


def dependency_violations(pyproject: str, lock: str) -> list[str]:
    found = []
    dependencies = tomllib.loads(pyproject)["project"].get("dependencies", [])
    if dependencies != DEPENDENCIES:
        found.append(
            f"pyproject.toml: [project].dependencies is {dependencies}, not"
            f" {DEPENDENCIES}. Add a runtime dependency only when the task needs"
            " it, and change DEPENDENCIES in the same change."
        )
    locked = [
        package["version"]
        for package in tomllib.loads(lock).get("package", [])
        if package.get("name") == "textual"
    ]
    if locked != [VERIFIED_TEXTUAL]:
        found.append(
            f"uv.lock: Textual {locked}, but the terminal handoff was verified on"
            f" {VERIFIED_TEXTUAL}. Check in the new version's source that"
            " App.suspend still skips resumption when an exception escapes it,"
            " run scripts/check_terminal.py in a real terminal, then change"
            " VERIFIED_TEXTUAL."
        )
    return found


def test_textual_is_the_one_runtime_dependency_at_the_verified_version() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert dependency_violations(pyproject, lock) == []


def test_dependency_rule_reports_a_new_dependency_and_a_textual_bump() -> None:
    pyproject = '[project]\ndependencies = ["textual>=8.2.8,<9", "rich>=14"]\n'
    lock = '[[package]]\nname = "textual"\nversion = "8.3.0"\n'
    found = dependency_violations(pyproject, lock)
    assert len(found) == 2
    assert found[0].startswith("pyproject.toml: [project].dependencies is")
    assert "rich>=14" in found[0]
    assert found[1].startswith("uv.lock: Textual ['8.3.0']")
    assert "App.suspend" in found[1] and "scripts/check_terminal.py" in found[1]


# 15. Plans -----------------------------------------------------------------


def plan_violations(paths: list[str]) -> list[str]:
    """Plans belong in ignored .local/plans/, never in docs/superpowers/plans/."""
    return [path for path in paths if path.startswith("docs/superpowers/plans/")]


def test_no_plan_is_tracked() -> None:
    assert plan_violations(tracked_files()) == []


def test_plan_rule_reports_a_tracked_plan() -> None:
    paths = ["docs/superpowers/specs/a.md", "docs/superpowers/plans/2026-12-06-x.md"]
    assert plan_violations(paths) == ["docs/superpowers/plans/2026-12-06-x.md"]


# 16. Markdown links --------------------------------------------------------

FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*")
INLINE_CODE = re.compile(r"(`+).+?\1")
LINK = re.compile(
    r"!?\[(?:[^\]\\]|\\.)*\]\(\s*(<[^>]*>|[^\s)]+)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
DEFINITION = re.compile(r" {0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")


def outside_fences(text: str) -> Iterator[tuple[int, str]]:
    """Numbered lines that are not inside a fenced code block."""
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE.fullmatch(line)
        if fence:
            if (
                match
                and match.group(1).startswith(fence)
                and not match.group(2).strip()
            ):
                fence = ""
        elif match:
            fence = match.group(1)
        else:
            yield number, line


def fenced_blocks(text: str) -> Iterator[tuple[int, str, str]]:
    """Line of the opening fence, info string and body of each fenced block."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = FENCE.fullmatch(lines[index])
        if match:
            start, body = index, []
            index += 1
            while index < len(lines):
                end = FENCE.fullmatch(lines[index])
                if end and end.group(1).startswith(match.group(1)):
                    if not end.group(2).strip():
                        break
                body.append(lines[index])
                index += 1
            yield start + 1, match.group(2).strip(), "\n".join(body) + "\n"
        index += 1


def slug(heading: str) -> str:
    """GitHub's anchor for a heading's text."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"<[^>]+>", "", text).lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(text: str) -> set[str]:
    """GitHub's heading anchors; a repeated one gets -1, -2 and so on."""
    found: set[str] = set()
    counts: dict[str, int] = {}
    for _, line in outside_fences(text):
        match = HEADING.fullmatch(line)
        if match:
            base = slug(match.group(2))
            count = counts.get(base, 0)
            counts[base] = count + 1
            found.add(base if count == 0 else f"{base}-{count}")
    return found


def link_violations(markdown: dict[str, str], paths: list[str]) -> list[str]:
    """Relative links and anchors in `markdown` (path to text) that miss `paths`
    (every tracked file) or their headings."""
    existing = set(paths)
    for path in paths:
        parent = posixpath.dirname(path)
        while parent:
            existing.add(parent)
            parent = posixpath.dirname(parent)
    found = []
    for file, text in markdown.items():
        for number, line in outside_fences(text):
            line = INLINE_CODE.sub("", line)
            targets = [m.group(1) for m in LINK.finditer(line)]
            targets += [m.group(1) for m in [DEFINITION.match(line)] if m]
            for target in targets:
                target = target.removeprefix("<").removesuffix(">")
                if SCHEME.match(target):
                    continue
                path, _, anchor = unquote(target).partition("#")
                if not path:
                    resolved = file
                elif path.startswith("/"):
                    resolved = posixpath.normpath(path.lstrip("/"))
                else:
                    resolved = posixpath.normpath(
                        posixpath.join(posixpath.dirname(file), path)
                    )
                if resolved not in existing:
                    found.append(f"{file}:{number}: {target} (no such file)")
                elif anchor and resolved.endswith(".md"):
                    if anchor not in anchors(markdown.get(resolved, "")):
                        found.append(f"{file}:{number}: {target} (no such heading)")
    return found


def test_markdown_links_and_anchors_resolve() -> None:
    paths = tracked_files()
    markdown = {
        path: (ROOT / path).read_text(encoding="utf-8")
        for path in paths
        if path.endswith(".md")
    }
    assert link_violations(markdown, paths) == []


def test_link_rule_reports_missing_files_and_headings() -> None:
    markdown = {
        "README.md": (
            "# SSH Workbench\n\n"
            "See [the guide](docs/guide.md#install) and [gone](docs/gone.md).\n"
            "[up](#ssh-workbench) [self](#missing) ![icon](docs/x.png)\n"
            "`[not a link](nowhere.md)`\n"
            "```\n[in a fence](nowhere.md)\n```\n"
            "[web](https://example.com/x#y) [mail](mailto:a@example.com)\n"
            "[outside](../elsewhere.md)\n\n"
            "[ref]: docs/guide.md#nowhere\n"
        ),
        "docs/guide.md": (
            "# Guide\n\n## Install\n\n## `ssh -G` and Match exec\n\n## Install\n"
            "[back](../README.md#ssh-workbench) [code](#ssh--g-and-match-exec)"
            " [second](#install-1) [third](#install-2)\n"
        ),
    }
    paths = ["README.md", "docs/guide.md"]
    assert link_violations(markdown, paths) == [
        "README.md:3: docs/gone.md (no such file)",
        "README.md:4: #missing (no such heading)",
        "README.md:4: docs/x.png (no such file)",
        "README.md:10: ../elsewhere.md (no such file)",
        "README.md:12: docs/guide.md#nowhere (no such heading)",
        "docs/guide.md:8: #install-2 (no such heading)",
    ]


def test_slugs_follow_github() -> None:
    assert slug("Install, upgrade and remove") == "install-upgrade-and-remove"
    assert (
        slug("TUI overhaul (Task 28), 2026-11-09") == "tui-overhaul-task-28-2026-11-09"
    )
    assert slug("`ssh -G` & [links](x.md)") == "ssh--g--links"


# 17. Changelog and install tags ---------------------------------------------

RELEASE = re.compile(r"(\d+)\.(\d+)\.(\d+) - (\d{4}-\d{2}-\d{2})")
INSTALL_TAG = re.compile(r"ssh-workbench@v([^\s`'\"|)\]]+)")


def changelog_violations(changelog: str, version: str) -> list[str]:
    """Unreleased first, then "X.Y.Z - YYYY-MM-DD" newest first, the newest
    being the project's version."""
    headings = [
        (number, line[3:].strip())
        for number, line in outside_fences(changelog)
        if line.startswith("## ")
    ]
    found = []
    if not headings or headings[0][1] != "Unreleased":
        first = headings[0] if headings else (0, "none")
        found.append(
            f"CHANGELOG.md:{first[0]}: first h2 is {first[1]!r}, not Unreleased"
        )
        headings = [(0, "Unreleased"), *headings]
    releases = []
    for number, title in headings[1:]:
        match = RELEASE.fullmatch(title)
        try:
            day = date.fromisoformat(match.group(4)) if match else None
        except ValueError:
            day = None
        if match is None or day is None:
            found.append(f"CHANGELOG.md:{number}: {title!r} is not X.Y.Z - YYYY-MM-DD")
            continue
        releases.append((number, tuple(int(part) for part in match.groups()[:3]), day))
    for (_, newer, newer_day), (number, older, older_day) in pairwise(releases):
        if not older < newer or older_day > newer_day:
            found.append(f"CHANGELOG.md:{number}: not newest first")
    newest = ".".join(map(str, releases[0][1])) if releases else None
    if newest != version:
        found.append(
            f"CHANGELOG.md: newest release {newest}, project version {version}"
        )
    return found


def install_tag_violations(texts: dict[str, str], version: str) -> list[str]:
    return [
        f"{file}:{number}: {match.group()} names v{match.group(1)}, not v{version}"
        for file, text in texts.items()
        for number, line in enumerate(text.splitlines(), 1)
        for match in INSTALL_TAG.finditer(line)
        if match.group(1) != version
    ]


def test_changelog_releases_end_at_the_project_version() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert changelog_violations(changelog, project_version()) == []


def test_install_lines_name_the_project_version() -> None:
    # README.md and the guide give the install command; whichever exist.
    texts = {
        name: (ROOT / name).read_text(encoding="utf-8")
        for name in ("README.md", "docs/guide.md")
        if (ROOT / name).is_file()
    }
    assert install_tag_violations(texts, project_version()) == []


def test_changelog_rule_reports_order_format_and_version() -> None:
    good = (
        "# Changelog\n\n## Unreleased\n\n"
        "## 0.4.1 - 2026-11-24\n\n## 0.4.0 - 2026-11-23\n"
    )
    assert changelog_violations(good, "0.4.1") == []
    assert changelog_violations(good.replace("## Unreleased\n\n", ""), "0.4.1") == [
        "CHANGELOG.md:3: first h2 is '0.4.1 - 2026-11-24', not Unreleased"
    ]
    swapped = (
        good.replace("0.4.1 - 2026-11-24", "X")
        .replace("0.4.0 - 2026-11-23", "0.4.1 - 2026-11-24")
        .replace("X", "0.4.0 - 2026-11-23")
    )
    assert changelog_violations(swapped, "0.4.1") == [
        "CHANGELOG.md:7: not newest first",
        "CHANGELOG.md: newest release 0.4.0, project version 0.4.1",
    ]
    assert changelog_violations(good, "0.4.2") == [
        "CHANGELOG.md: newest release 0.4.1, project version 0.4.2"
    ]
    assert changelog_violations(good.replace("2026-11-23", "2026-11-31"), "0.4.1") == [
        "CHANGELOG.md:7: '0.4.0 - 2026-11-31' is not X.Y.Z - YYYY-MM-DD"
    ]
    assert changelog_violations(good.replace(" - 2026-11-24", ""), "0.4.1") == [
        "CHANGELOG.md:5: '0.4.1' is not X.Y.Z - YYYY-MM-DD",
        "CHANGELOG.md: newest release 0.4.0, project version 0.4.1",
    ]


def test_install_tag_rule_reports_a_stale_tag() -> None:
    texts = {
        "README.md": "uv tool install git+https://example.com/ssh-workbench@v0.4.1\n",
        "docs/guide.md": "| x | `uv tool install ssh-workbench@v0.4.0` |\n",
    }
    assert install_tag_violations(texts, "0.4.1") == [
        "docs/guide.md:1: ssh-workbench@v0.4.0 names v0.4.0, not v0.4.1"
    ]


# 18. README example --------------------------------------------------------


def example_violations(markdown: str, folder: Path) -> list[str]:
    """TOML examples in README.md that the real loader refuses."""
    found = []
    for number, info, body in fenced_blocks(markdown):
        if info.split()[:1] == ["toml"]:
            path = folder / f"example-{number}.toml"
            path.write_text(body, encoding="utf-8")
            try:
                load_machines(path)
            except ConfigError as error:
                found.append(f"README.md:{number}: {error}")
    return found


def test_readme_example_loads(tmp_path: Path) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert [info for _, info, _ in fenced_blocks(readme) if info == "toml"]
    assert example_violations(readme, tmp_path) == []


def test_example_rule_reports_a_file_the_loader_refuses(tmp_path: Path) -> None:
    readme = (
        "# x\n\n```sh\nnot = toml [\n```\n\n"
        '```toml\nschema_version = 2\n\n[[machines]]\nid = "web"\n'
        'name = "Web"\nalias = "web"\n```\n\n'
        '```toml\nschema_version = 2\n\n[[machines]]\nid = "web"\nnmae = "Web"\n```\n\n'
        "```toml\nschema_version = 3\n```\n"
    )
    found = example_violations(readme, tmp_path)
    assert [item.split(":")[1] for item in found] == ["16", "24"]
    assert found[0].startswith("README.md:16: machines[1]: unknown field;")
