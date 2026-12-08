"""Property: a machine file path the generated file can't hold is refused.

Bug class (a6d47e9): the path check refused C0 controls and DEL but not lone
surrogates, which Python gives a folder name byte that isn't UTF-8; the header
was then built and the UTF-8 write failed with UnicodeEncodeError after the SSH
folder was created. For every path, format_exports refuses it with the path
message exactly when it holds a C0 control, DEL or a lone surrogate, and
otherwise returns UTF-8-encodable text naming the path; write_exports from a
path holding a surrogate raises that ExportError and touches nothing.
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
    format_exports,
    write_exports,
)

BOX = Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True)
REFUSED = "Can't export: the machine file's path can't be written to an SSH config."
USER_CONFIG = b"Host mine\n    HostName 192.0.2.10\n"
SURROGATES = st.characters(min_codepoint=0xD800, max_codepoint=0xDFFF)
# Surrogates and controls are drawn often, so most paths hold one or the other.
ANY_CHARACTER = (
    SURROGATES
    | st.characters(max_codepoint=0x9F, exclude_characters=["/"])
    | st.characters(exclude_characters=["/"])
)
WRITABLE = st.characters(
    exclude_categories=("Cs",),
    exclude_characters=[chr(c) for c in range(32)] + ["\x7f", "/"],
)


def unwritable(character: str) -> bool:
    return (
        ord(character) < 32
        or ord(character) == 127
        or 0xD800 <= ord(character) <= 0xDFFF
    )


def machine_file(root: Path, parts: list[str]) -> Path:
    return root.joinpath("files", *parts, "machines.toml")


# Joined from single characters: st.text merges the alphabets into one that
# leaves surrogates out.
NAMES = st.lists(ANY_CHARACTER, min_size=1, max_size=8).map("".join)


@given(parts=st.lists(NAMES, max_size=3))
def test_a_path_is_refused_exactly_when_it_holds_an_unwritable_character(
    parts: list[str],
) -> None:
    source = machine_file(Path("/fictional"), parts)
    try:
        outcome = ("written", format_exports([BOX], source))
    except ExportError as error:
        outcome = ("refused", str(error))

    if any(unwritable(c) for c in str(source)):
        assert outcome == ("refused", REFUSED)
    else:
        kind, text = outcome
        assert kind == "written"
        assert text.encode("utf-8").decode("utf-8") == text
        assert text.split("\n")[1] == f"# Machine file: {source}"


@st.composite
def surrogate_parts(draw: st.DrawFn) -> list[str]:
    """Folder names of writable characters, one of them holding a lone surrogate."""
    parts = draw(st.lists(st.text(WRITABLE, max_size=8), min_size=1, max_size=3))
    at = draw(st.integers(0, len(parts) - 1))
    cut = draw(st.integers(0, len(parts[at])))
    surrogate = draw(SURROGATES)
    parts[at] = parts[at][:cut] + surrogate + parts[at][cut:]
    return parts


@given(parts=surrogate_parts(), folder_exists=st.booleans())
def test_a_surrogate_path_is_refused_before_anything_is_written(
    parts: list[str], folder_exists: bool
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        folder = root / "ssh"
        if folder_exists:
            folder.mkdir()
            (folder / "config").write_bytes(USER_CONFIG)
        source = machine_file(root, parts)

        try:
            write_exports(folder, [BOX], source)
            outcome = None
        except Exception as error:  # the property names the one error allowed
            outcome = (type(error).__name__, str(error))

        assert outcome == ("ExportError", REFUSED)
        assert not (folder / EXPORT_NAME).exists()
        if folder_exists:
            assert sorted(p.name for p in folder.iterdir()) == ["config"]
            assert (folder / "config").read_bytes() == USER_CONFIG
        else:
            assert not folder.exists()
