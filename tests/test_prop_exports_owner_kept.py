"""Property: one SSH folder serves every machine file. Over any order of saves
from several machine files, the generated file holds the exports of the machine
file that first wrote it, a save from another machine file never changes it,
and that save is refused exactly when it has something to export. Temporary
folders only."""

import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import Machine
from ssh_workbench.exports import (
    EXPORT_NAME,
    ExportError,
    format_exports,
    write_exports,
)

POOL = (
    Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True),
    Machine(
        "plain",
        "Plain",
        user="dev",
        addresses=("192.0.2.63",),
        port=2200,
        key="~/.ssh/id_plain",
        export_alias=True,
    ),
    Machine("quiet", "Quiet", addresses=("192.0.2.62",)),
    Machine("garden", "Garden", alias="garden-host"),
)
# Folder names for three different machine files; Linux and NTFS allow each.
FILES = ("one/machines.toml", "two words/machines.toml", "dir\u2028tail/other.toml")
# Spellings of the same file that differ only lexically.
SPELLINGS = ("{0}", "{1}/./{2}", "{1}/absent/../{2}")

saves = st.lists(
    st.tuples(
        st.integers(min_value=0, max_value=len(FILES) - 1),
        st.sampled_from(SPELLINGS),
        st.lists(st.sampled_from(POOL), unique_by=lambda machine: machine.id),
    ),
    min_size=1,
    max_size=6,
)


def spelled(root: Path, index: int, spelling: str) -> Path:
    relative = FILES[index]
    parent, name = relative.rsplit("/", 1)
    return Path(os.path.join(root, spelling.format(relative, parent, name)))


@given(saves)
def test_the_first_machine_file_keeps_the_generated_file(
    steps: list[tuple[int, str, list[Machine]]],
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        folder = root / "ssh"
        generated = folder / EXPORT_NAME
        owner: int | None = None
        owner_text = ""
        for index, spelling, machines in steps:
            source = spelled(root, index, spelling)
            exported = any(machine.export_alias for machine in machines)
            before = generated.read_bytes() if generated.exists() else None
            if owner is not None and owner != index:
                if exported:
                    with pytest.raises(ExportError) as caught:
                        write_exports(folder, machines, source)
                    assert str(caught.value) == (
                        f"{EXPORT_NAME} holds the exports of {owner_text}; this "
                        "machine file's exports were not written."
                    )
                else:
                    write_exports(folder, machines, source)
                after = generated.read_bytes() if generated.exists() else None
                assert after == before, (index, owner)
                continue
            write_exports(folder, machines, source)
            if before is None and not exported:
                assert not generated.exists()
                continue
            assert generated.read_text(encoding="utf-8") == format_exports(
                machines, source
            )
            owner, owner_text = index, str(source)
