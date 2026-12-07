"""Property: include_present ends a line only at a line feed, as OpenSSH does.

The docs promise that a commented Include does not count. To OpenSSH,
`# note<c>Include ssh-workbench.config` is one comment for each separator
below: `ssh -G -F` on such a fictional file never read the included file
(OpenSSH 10.6p2). str.splitlines breaks there, so include_present saw an
Include line, reported it present, and the app never offered the line.
"""

import pytest

from ssh_workbench.exports import include_present


@pytest.mark.parametrize(
    "separator",
    ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"],
    ids=lambda s: f"U+{ord(s):04X}",
)
def test_a_comment_holding_a_python_line_break_does_not_count(separator: str) -> None:
    assert include_present(f"# note{separator}Include ssh-workbench.config\n") is False


def test_an_include_on_its_own_crlf_line_still_counts() -> None:
    assert include_present("# note\r\nInclude ssh-workbench.config\r\n") is True
