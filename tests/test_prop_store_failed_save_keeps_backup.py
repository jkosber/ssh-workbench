"""A save that fails leaves the machine file and the previous backup as they
were (roadmap backlog, from Task 9).

Each file-system step of a save fails in turn, on a fictional machine file in a
temporary folder. A step before the new file is in place raises SaveError and
changes nothing, the previous backup included. Only the step that replaces the
backup comes after the new file is in place: the save then stands, the previous
backup stays, and the caller is told once that the backup is stale.
"""

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from ssh_workbench.config import Machine, format_machines, read_machine_text
from ssh_workbench.store import SaveError, save_machines

FILE = "machines.toml"
BACKUP = "machines.toml.bak"
ORIGINAL = b"# fictional notes\nschema_version = 2\nmachines = []\n"
OLD_BACKUP = b"schema_version = 2\nmachines = []\n# older\n"
MACHINES = [Machine("lab", "Lab", addresses=("192.0.2.10",))]
NEW = format_machines(MACHINES).encode("utf-8")


def contents(folder: Path) -> dict[str, bytes]:
    return {item.name: item.read_bytes() for item in folder.iterdir()}


class Faults:
    """Names each step, with the file a replace writes, and fails one."""

    def __init__(self, fail_at: int | None, error: BaseException | None) -> None:
        self.fail_at = fail_at
        self.error = error
        self.steps: list[str] = []

    def step(self, name: str) -> None:
        index = len(self.steps)
        self.steps.append(name)
        if index == self.fail_at:
            assert self.error is not None
            raise self.error


@contextmanager
def injected(faults: Faults) -> Iterator[Faults]:
    real_mkstemp, real_fsync = tempfile.mkstemp, os.fsync
    real_copymode, real_replace = shutil.copymode, os.replace

    def wrap(name, real):
        def wrapped(*args, **kwargs):
            faults.step(name)
            return real(*args, **kwargs)

        return wrapped

    def replace(source, target):
        faults.step(f"replace {Path(target).name}")
        return real_replace(source, target)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tempfile, "mkstemp", wrap("mkstemp", real_mkstemp))
        patch.setattr(os, "fsync", wrap("fsync", real_fsync))
        patch.setattr(shutil, "copymode", wrap("copymode", real_copymode))
        patch.setattr(os, "replace", replace)
        yield faults


def prepare(root: Path, backup: bool) -> tuple[Path, str]:
    path = root / FILE
    path.write_bytes(ORIGINAL)
    if backup:
        (root / BACKUP).write_bytes(OLD_BACKUP)
    return path, read_machine_text(path)


def steps_of_a_save(backup: bool) -> list[str]:
    with tempfile.TemporaryDirectory() as root:
        path, expected = prepare(Path(root), backup)
        stale: list[str] = []
        with injected(Faults(None, None)) as faults:
            save_machines(
                path, MACHINES, expected, backup_failed=lambda: stale.append("stale")
            )
        assert stale == []
        return faults.steps


ERRORS = {
    "disk-full": (OSError(28, "fictional"), "could not write"),
    "denied": (PermissionError(13, "fictional"), "permission denied"),
    "interrupt": (KeyboardInterrupt(), None),
}


@pytest.mark.parametrize("backup", [False, True])
@pytest.mark.parametrize("kind", list(ERRORS))
def test_a_failed_save_leaves_the_file_and_the_previous_backup(
    backup: bool, kind: str
) -> None:
    steps = steps_of_a_save(backup)
    assert steps.count(f"replace {FILE}") == 1
    error, reason = ERRORS[kind]
    for fail_at, step in enumerate(steps):
        # Whether the new file was already in place when this step failed.
        saved = f"replace {FILE}" in steps[:fail_at]
        with tempfile.TemporaryDirectory() as root:
            path, expected = prepare(Path(root), backup)
            before = contents(Path(root))
            stale: list[str] = []

            def save() -> str:
                return save_machines(
                    path,
                    MACHINES,
                    expected,
                    backup_failed=lambda: stale.append("stale"),
                )

            with injected(Faults(fail_at, error)):
                if reason is None:
                    with pytest.raises(KeyboardInterrupt):
                        save()
                elif saved:
                    # The new file is in place: the save stands.
                    assert save() == NEW.decode()
                else:
                    with pytest.raises(SaveError) as caught:
                        save()
                    assert str(caught.value) == (
                        f"Could not save the machine file: {reason}."
                    )
            after = contents(Path(root))
            if saved:
                want = {FILE: NEW, **({BACKUP: OLD_BACKUP} if backup else {})}
                assert after == want, step
            else:
                assert after == before, step
            # Only a save that stands with a stale backup says so, once.
            assert stale == (["stale"] if saved and reason else []), step
