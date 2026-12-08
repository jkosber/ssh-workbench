"""A save never leaves a temporary file, keeps the machine file's mode, and gives
the backup the private default mode instead of the file's.

Regression class for 82b586f: the backup copied the machine file's mode, so a
read-only file gave a read-only backup that later saves could not replace on
Windows. For any owner-readable mode of the machine file, a save either
replaces the file, keeping its mode, and writes the old bytes to an
owner-writable backup with mode 0o600, or refuses with a SaveError and leaves
the file as it was; either way no temporary file is left behind.
"""

import os
import stat
import sys
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.config import Machine, read_machines
from ssh_workbench.store import SaveError, backup_path, save_machines

ORIGINAL = b"schema_version = 2\nmachines = []\n"

# Every mode the owner can read; the loader has to read the file first.
MODES = st.integers(0, 0o777).map(lambda mode: mode | stat.S_IRUSR)


@settings(max_examples=40)
@given(mode=MODES, saves=st.integers(1, 3))
def test_save_keeps_the_file_mode_and_never_copies_it_to_the_backup(
    mode: int, saves: int
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        path = folder / "machines.toml"
        path.write_bytes(ORIGINAL)
        path.chmod(mode)
        try:
            for number in range(saves):
                before = path.read_bytes()
                _, loaded = read_machines(path)
                machines = [
                    Machine(f"m{index}", "M", alias=f"m{index}-host")
                    for index in range(number + 1)
                ]
                try:
                    text = save_machines(path, machines, loaded)
                except SaveError as error:
                    assert str(error) == (
                        "Could not save the machine file: permission denied."
                    )
                    assert path.read_bytes() == before
                    saved = False
                else:
                    assert path.read_bytes() == text.encode("utf-8")
                    assert backup_path(path).read_bytes() == before
                    saved = True
                names = sorted(item.name for item in folder.iterdir())
                assert [name for name in names if name.endswith(".tmp")] == []
                if sys.platform != "win32":
                    assert stat.S_IMODE(path.stat().st_mode) == mode
                if backup_path(path).exists():
                    assert os.access(backup_path(path), os.W_OK)
                    if sys.platform != "win32":
                        assert stat.S_IMODE(backup_path(path).stat().st_mode) == 0o600
                if not saved:
                    break
        finally:
            for item in folder.iterdir():
                item.chmod(stat.S_IREAD | stat.S_IWRITE)
