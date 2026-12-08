"""Property: computers that share a machine file keep separate alias state.

Fix 044cd86 (state file): the state file was named after the machine file
only, so two computers syncing one machine file overwrote each other's state,
and each then read the other's as no state.
"""

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    load_state,
    save_state,
    state_path,
)

# Host names as computers report them: letters, digits and inner hyphens.
COMPUTERS = st.from_regex(
    r"[A-Za-z0-9]([A-Za-z0-9-]{0,14}[A-Za-z0-9])?", fullmatch=True
)
STEMS = st.from_regex(r"[a-z][a-z0-9_-]{0,10}", fullmatch=True)
NAMES = st.lists(st.sampled_from(("garden-host", "hop-host", "lab-host")), unique=True)
RECORD = AliasRecord("192.0.2.10", "dev", 22)


def path_for(machine_file: Path, computer: str) -> Path:
    return state_path(machine_file, computer)


def memories(names: list[str]) -> AliasMemory:
    return AliasMemory(tuple(names), {name: RECORD for name in names[:1]}, {})


# Each example saves up to three files atomically, with fsync.
@settings(max_examples=30)
@given(
    STEMS,
    st.lists(COMPUTERS, min_size=2, max_size=3, unique_by=str.lower),
    st.lists(NAMES.map(memories), min_size=3, max_size=3),
)
def test_each_computer_reads_back_its_own_state(
    stem: str, computers: list[str], states: list[AliasMemory]
) -> None:
    with tempfile.TemporaryDirectory() as folder:
        machine_file = Path(folder) / f"{stem}.toml"
        machine_file.write_text("", encoding="utf-8")
        paths = [path_for(machine_file, computer) for computer in computers]

        for path, computer, state in zip(paths, computers, states, strict=False):
            save_state(path, format_state(state, computer))

        assert len(set(paths)) == len(computers)
        for path, computer, state in zip(paths, computers, states, strict=False):
            assert path.parent == machine_file.parent
            assert path != machine_file
            assert load_state(path, computer) == state
        assert machine_file.read_text(encoding="utf-8") == ""
