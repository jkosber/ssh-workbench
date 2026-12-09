"""List literal Host names from the user's SSH config; read nothing else.

Only `Host` and `Include` lines are interpreted. An `Include` target whose name,
or whose resolved name when it is a symbolic link, looks like a key file,
`known_hosts` or `authorized_keys` is never opened; the rule goes by name, so a
key file with an ordinary name, or a hard link to one, is read like any target.

`config_line` and `config_words` read one line as OpenSSH does. `exports.py`
uses them too, to find its `Include` line, so a change to them changes both.
"""

import glob
import os
import re
from pathlib import Path

from ssh_workbench.config import is_valid_ssh_alias

# OpenSSH stops following Include lines at the same depth.
_MAX_DEPTH = 16
_MAX_BYTES = 1_000_000
# OpenSSH ends the keyword at a space, a tab, a CR or one "=", and an argument
# only at a space or a tab; \s would also split at FF, VT and Unicode spaces.
_KEYWORD = re.compile(r"[ \t\r]*([A-Za-z]+)(?:[ \t\r]*=[ \t\r]*|[ \t\r]+)(.*)")
_WORD = re.compile(r'"([^"]*)"|([^ \t]+)')
# What OpenSSH strips from the end of a line before reading it.
_LINE_END = " \t\r\n\f"
_NEVER_READ = re.compile(
    r"id_.*|.*\.(pub|pem|ppk|key)|known_hosts.*|authorized_keys.*", re.I
)


def ssh_folder_override() -> Path | None:
    """SSH_WORKBENCH_SSH_DIR when it is an absolute path; tests and checks set it."""
    override = Path(os.environ.get("SSH_WORKBENCH_SSH_DIR", ""))
    return override if override.is_absolute() else None


def ssh_folder() -> Path | None:
    """The user's SSH folder, or SSH_WORKBENCH_SSH_DIR when it is absolute."""
    override = ssh_folder_override()
    if override is not None:
        return override
    try:
        return Path.home() / ".ssh"
    except RuntimeError:
        return None


def host_names(folder: Path, skip: Path | None = None) -> list[str]:
    """Literal `Host` names from `folder/config` and its includes, first seen first.

    Patterns with `*`, `?` or `!` and names that fail the alias rule are skipped.
    In an `Include`, `~` means the folder's parent, so an overridden folder
    never leads back to the real one. `skip` is never read: Workbench passes its
    own generated file, so only the user's names count.
    """
    names: list[str] = []
    seen: set[Path] = set()
    if skip is not None:
        try:
            seen.add(skip.resolve())
        except OSError, RuntimeError:
            pass
    _read(folder / "config", folder, 0, seen, names)
    return names


def _read(
    path: Path, folder: Path, depth: int, seen: set[Path], names: list[str]
) -> None:
    if depth > _MAX_DEPTH or _NEVER_READ.fullmatch(path.name):
        return
    try:
        resolved = path.resolve()
        if _NEVER_READ.fullmatch(resolved.name):
            return
        if resolved in seen or not path.is_file() or path.stat().st_size > _MAX_BYTES:
            return
        seen.add(resolved)
        text = path.read_bytes().decode("utf-8", "replace")
    except OSError, RuntimeError, ValueError:
        return
    # As for SSH, only LF ends a line: str.splitlines also breaks at CR, FF and
    # the Unicode separators, which would cut one OpenSSH line in two.
    for line in text.split("\n"):
        # OpenSSH reads a line only up to its first NUL byte.
        parsed = config_line(line.split("\x00", 1)[0])
        if parsed is None:
            continue
        keyword, arguments = parsed
        if keyword == "host":
            for word in config_words(arguments):
                if (
                    not any(character in word for character in "*?!")
                    and is_valid_ssh_alias(word)
                    and word not in names
                ):
                    names.append(word)
        elif keyword == "include":
            for word in config_words(arguments):
                for target in _include_targets(word, folder):
                    _read(target, folder, depth + 1, seen, names)


def config_line(line: str) -> tuple[str, str] | None:
    """An SSH config line's keyword, lowercased, and the text after it, or None
    when the line holds no keyword. The line's end is stripped as OpenSSH
    strips it; a BOM or a NUL byte is the caller's to handle."""
    match = _KEYWORD.match(line.rstrip(_LINE_END))
    if match is None:
        return None
    return match.group(1).lower(), match.group(2)


def config_words(text: str) -> list[str]:
    """The words of a config line's arguments, quoted or bare, up to a word that
    starts with `#`."""
    words = []
    for match in _WORD.finditer(text):
        quoted, plain = match.groups()
        if plain is not None and plain.startswith("#"):
            break
        words.append(quoted if quoted is not None else plain)
    return words


def _include_targets(word: str, folder: Path) -> list[Path]:
    if word == "~" or word.startswith(("~/", "~\\")):
        pattern = folder.parent / word[2:]
    elif Path(word).is_absolute():
        pattern = Path(word)
    else:
        pattern = folder / word
    # OpenSSH reads the files a pattern matches in lexical order.
    return [Path(match) for match in sorted(glob.glob(str(pattern)))]
