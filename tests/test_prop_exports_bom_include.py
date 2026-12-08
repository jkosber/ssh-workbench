"""Property: a byte-order mark before the SSH config's first line never hides
an Include of the generated file, and the line add_include writes is always
found again, whatever the config's lines, line endings or BOM. Temporary files
only."""

import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.exports import INCLUDE_LINE, add_include, include_present

BOM = chr(0xFEFF)
known_lines = st.sampled_from(
    [
        "Include ssh-workbench.config",
        "include=ssh-workbench.config",
        '  Include "~/.ssh/ssh-workbench.config"',
        "Include other.config ssh-workbench.config",
        "Include other.config",
        "Include ssh-workbench.config.bak",
        "Host fictional-a",
        "    HostName 192.0.2.10",
        "Match host fictional-b",
        "# a comment",
        "",
    ]
)
free_lines = st.text(
    st.characters(exclude_characters="\r\n", exclude_categories=("Cs",)), max_size=20
)
lines = st.lists(st.one_of(known_lines, free_lines), max_size=6)


def joined(parts: list[str], newline: str) -> str:
    return "".join(part + newline for part in parts)


@given(lines, st.sampled_from(["\n", "\r\n"]))
def test_a_leading_bom_never_changes_whether_the_include_is_present(
    parts: list[str], newline: str
) -> None:
    text = joined(parts, newline)
    # One BOM, the file's encoding mark; the text itself starts with no other.
    if text.startswith(BOM):
        text = text[1:]

    assert include_present(BOM + text) is include_present(text)


@given(lines, st.sampled_from(["\n", "\r\n"]), st.booleans())
def test_the_line_add_include_writes_is_found_after_any_config(
    parts: list[str], newline: str, with_bom: bool
) -> None:
    body = joined(parts, newline).removeprefix(BOM).encode("utf-8")
    original = (b"\xef\xbb\xbf" if with_bom else b"") + body
    with tempfile.TemporaryDirectory() as temporary:
        config = Path(temporary) / "config"
        config.write_bytes(original)

        add_include(config)

        written = config.read_bytes()
    bom = b"\xef\xbb\xbf" if with_bom else b""
    line_end = b"\r\n" if b"\r\n" in original else b"\n"
    assert written == bom + INCLUDE_LINE.encode() + line_end + body
    assert include_present(written.decode("utf-8", "replace"))
