"""Helpers for K's key setup: the home folder, notes printed while the
terminal is handed over, the login test's outcome, the note naming keys
an alias's config offers without a public key, and the choice each key
becomes.
"""

from collections.abc import Sequence
from pathlib import Path

from ssh_workbench.config import Machine
from ssh_workbench.forms import KeyChoice
from ssh_workbench.status import AliasTarget


def _home() -> Path | None:
    try:
        return Path.home()
    except RuntimeError:
        return None


def _note(line: str) -> None:
    """Print an informational line while the terminal is handed over. A stdout
    that fails loses the line, never the handoff: Textual 8.2.8 resumes only
    when its suspend block exits normally."""
    try:
        print(line, flush=True)
    except OSError, ValueError:
        pass


def _test_failed(
    machine: Machine, setting: str | None, status: int | None, hint: str | None
) -> str:
    """Why the login test did not show key login works; `status` is None when
    Ctrl+C interrupted it, and an interrupted test says nothing about keys."""
    if status is None:
        message = "The key was installed, but the login test was interrupted."
    else:
        message = (
            "The key was installed, but key-only login failed "
            f"(SSH exited with status {status})."
        )
        if hint:
            message += f" {hint}"
    if setting != machine.key:
        message += " The key was not saved as this machine's key."
    return message


def _unlisted_text(names: Sequence[str]) -> str | None:
    if not names:
        return None
    if len(names) == 1:
        return (
            f"Not listed: {names[0]}, which your SSH config offers, has no valid "
            ".pub file."
        )
    listed = f"{', '.join(names[:-1])} and {names[-1]}"
    return (
        f"Not listed: {listed}, which your SSH config offers, have no valid .pub file."
    )


def _identity_value(private: Path, home: Path | None) -> str:
    if home is not None and private.parent == home / ".ssh":
        return f"~/.ssh/{private.name}"
    value = str(private)
    return f'"{value}"' if " " in value else value


def _agent_hint(alias: str, private: Path, home: Path | None) -> str:
    return (
        f"Your SSH config names {private.name}.pub for {alias}, which SSH uses "
        "only through an agent that holds the key; without one, add this line "
        f"under Host {alias}: IdentityFile {_identity_value(private, home)}"
    )


def _key_choice(
    machine: Machine,
    target: AliasTarget | None,
    private: Path,
    label: str,
    home: Path | None,
    create: bool = False,
) -> KeyChoice:
    """A choice that an alias's own SSH config does not name explains the line
    it would need; Workbench never edits that config."""
    alias = machine.alias
    if alias is None:
        return KeyChoice(private, label, create)
    if target is None:
        # Without an answer from ssh -G, which keys the config names is unknown.
        note = (
            f"Your SSH config couldn't be read for {alias}, so Workbench can't "
            "tell whether it names this key."
        )
        return KeyChoice(private, label, create, note, note)
    line = f"IdentityFile {_identity_value(private, home)}"
    note = (
        f"Your SSH config doesn't name this key for {alias}. Add this line under "
        f"Host {alias}; Workbench never edits the config: {line}"
    )
    if target is not None and target.identities_only:
        hint = (
            f"Your SSH config offers only its own keys for {alias} (IdentitiesOnly); "
            f"add this line under Host {alias}: {line}"
        )
    else:
        hint = (
            f"Your SSH config doesn't name this key for {alias}; add this line "
            f"under Host {alias}: {line}"
        )
    return KeyChoice(private, label, create, note, hint)
