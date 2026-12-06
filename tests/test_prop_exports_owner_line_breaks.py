"""Property: the machine file named in ssh-workbench.config reads back whole.

Bug class (074fe78): the owner line was split with `str.splitlines`, which also
breaks at U+0085, U+2028 and U+2029; those pass the path check, so a machine file
path holding one read back cut short and its own second save was refused. For
every path the export accepts, the owner read back is the path itself: a second
save from it succeeds and another machine file is told that exact path.
Temporary folders only; the machine file's folders are never created.
"""

import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import Machine
from ssh_workbench.exports import (
    EXPORT_NAME,
    ExportError,
    _owner,
    format_exports,
    write_exports,
)

BOX = Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True)
# The characters str.splitlines breaks at that the path check lets through.
LINE_BREAKS = "\x85\u2028\u2029"
# The path check refuses C0 controls, DEL and lone surrogates; "/" splits names.
WRITABLE = st.characters(
    exclude_categories=("Cs",),
    exclude_characters=[chr(c) for c in range(32)] + ["\x7f", "/"],
)
# No "." or "..", so two machine files under different folders never meet.
# Joined from single characters: st.text merges the two alphabets into one,
# where the three line breaks are seldom drawn.
NAMES = (
    st.lists(st.sampled_from(LINE_BREAKS) | WRITABLE, min_size=1, max_size=12)
    .map("".join)
    .filter(lambda name: name not in (".", ".."))
)
PARTS = st.lists(NAMES, min_size=1, max_size=3)


def machine_file(root: Path, parts: list[str]) -> Path:
    return root.joinpath("files", *parts, "machines.toml")


@given(parts=PARTS)
def test_a_second_save_from_any_writable_path_keeps_its_exports(
    parts: list[str],
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        folder = root / "ssh"
        source = machine_file(root, parts)

        refusals = []
        for _ in range(2):
            try:
                write_exports(folder, [BOX], source)
            except ExportError as error:
                refusals.append(str(error))

        assert refusals == []
        exported = folder / EXPORT_NAME
        assert exported.read_text(encoding="utf-8") == format_exports([BOX], source)
        assert _owner(exported) == str(source)


@given(parts=PARTS, other=PARTS)
def test_another_machine_file_is_told_the_owners_whole_path(
    parts: list[str], other: list[str]
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        folder = root / "ssh"
        source = machine_file(root, parts)
        # A sibling folder, so the two paths never name the same file.
        intruder = root.joinpath("other", *other, "machines.toml")
        write_exports(folder, [BOX], source)
        before = (folder / EXPORT_NAME).read_bytes()

        refusals = []
        try:
            write_exports(folder, [BOX], intruder)
        except ExportError as error:
            refusals.append(str(error))

        assert refusals == [
            f"{EXPORT_NAME} holds the exports of {source}; this machine file's "
            "exports were not written."
        ]
        assert (folder / EXPORT_NAME).read_bytes() == before
