"""A machine file without write permission is refused before anything is written.

POSIX replaces a read-only file's directory entry without complaint; Windows
refuses. save_machines refuses on every platform, so the user's read-only file,
its backup and the folder keep their bytes until the file is writable again.
"""

import os
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.config import Link, Machine, format_machines, read_machines
from ssh_workbench.store import (
    FileChangedError,
    SaveError,
    backup_path,
    save_machines,
)

pytestmark = pytest.mark.skipif(
    os.name == "posix" and os.geteuid() == 0, reason="root writes read-only files"
)

REFUSED = "Could not save the machine file: permission denied."
IDS = ["garden", "studio", "lab", "mint", "orchard"]


@st.composite
def machines(draw: st.DrawFn) -> list[Machine]:
    ids = draw(st.lists(st.sampled_from(IDS), unique=True, max_size=4))
    result = []
    for machine_id in ids:
        name = draw(st.sampled_from([machine_id.title(), f"{machine_id} box", "Café"]))
        if draw(st.booleans()):
            machine = Machine(machine_id, name, alias=f"{machine_id}-host")
        else:
            machine = Machine(
                machine_id,
                name,
                user=draw(st.none() | st.sampled_from(["dev", "ops"])),
                addresses=(f"{machine_id}.example",),
                port=draw(st.none() | st.integers(1, 65535)),
            )
        if draw(st.booleans()):
            link = Link("Docs", f"https://example.com/{machine_id}")
            machine = Machine(**{**vars(machine), "links": (link,)})
        result.append(machine)
    return result


# Read-only for the owner, whatever the group and others may do. On Windows
# chmod sets the read-only flag from the missing stat.S_IWRITE bit alone.
READ_ONLY_MODES = st.sampled_from([0o400, 0o440, 0o444, 0o500, 0o555, 0o470, 0o477])
# How the file on disk was written: by Workbench, with Windows line ends, or
# with a hand-written comment on top.
SPELLINGS = st.sampled_from(["plain", "crlf", "comment"])


def spelled(text: str, spelling: str) -> bytes:
    if spelling == "crlf":
        text = text.replace("\n", "\r\n")
    elif spelling == "comment":
        text = "# Hand-written notes\n" + text
    return text.encode("utf-8")


def snapshot(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {
        item.name: (item.read_bytes(), stat.S_IMODE(item.stat().st_mode))
        for item in sorted(folder.iterdir())
    }


# Each example saves twice with fsync; the gate keeps to 25 of them.
@settings(max_examples=25)
@given(
    on_disk=machines(),
    wanted=machines(),
    spelling=SPELLINGS,
    mode=READ_ONLY_MODES,
    old_backup=st.none() | st.binary(max_size=40),
)
def test_read_only_machine_file_is_refused_before_anything_is_written(
    on_disk: list[Machine],
    wanted: list[Machine],
    spelling: str,
    mode: int,
    old_backup: bytes | None,
) -> None:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        path = folder / "machines.toml"
        original = spelled(format_machines(on_disk), spelling)
        path.write_bytes(original)
        if old_backup is not None:
            backup_path(path).write_bytes(old_backup)
        _, loaded = read_machines(path)
        path.chmod(mode)
        try:
            before = snapshot(folder)
            try:
                result = save_machines(path, wanted, loaded)
            except FileChangedError as error:
                outcome = f"FileChangedError: {error}"
            except SaveError as error:
                outcome = str(error)
            else:
                outcome = None
            after = snapshot(folder)
        finally:
            path.chmod(stat.S_IREAD | stat.S_IWRITE)

        if format_machines(wanted) == loaded:
            # Nothing to change: the save succeeds without touching the file.
            assert outcome is None
            assert result == loaded
        else:
            assert outcome == REFUSED
        # Either way the file keeps its bytes and mode, the backup is untouched
        # and no temporary file is left.
        assert after == before

        # Once the user makes the file writable, the same save goes through.
        text = save_machines(path, wanted, loaded)
        if text == loaded:
            assert path.read_bytes() == original
        else:
            assert path.read_bytes() == text.encode("utf-8")
            assert backup_path(path).read_bytes() == original
