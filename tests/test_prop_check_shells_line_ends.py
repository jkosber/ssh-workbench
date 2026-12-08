"""The shell check's script reaches sh on another machine, which reads a CR
as part of a word: whatever line ends the output stream would write, the
printed script has LF line ends only."""

import io
import string
import sys

import check_shells
import pytest
from hypothesis import given
from hypothesis import strategies as st

# Names check_shells accepts that argparse reads as values, not options.
SHELL_NAME = st.text(
    string.ascii_letters + string.digits + "._+-", min_size=1, max_size=12
).filter(lambda name: not name.startswith("-"))
# The newline settings a text stream can have; Windows' default writes CRLF.
NEWLINES = (None, "", "\n", "\r", "\r\n")


@given(
    shells=st.none() | st.lists(SHELL_NAME, min_size=1, max_size=5),
    newline=st.sampled_from(NEWLINES),
)
def test_the_printed_script_has_lf_line_ends_on_any_stream(
    shells: list[str] | None, newline: str | None
) -> None:
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="utf-8", newline=newline)
    argv = ["check_shells.py"]
    if shells is not None:
        argv += ["--shells", *shells]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", argv)
        patch.setattr(sys, "stdout", stream)
        assert check_shells.main() == 0
    stream.flush()
    printed = buffer.getvalue()

    named = list(check_shells.SHELLS) if shells is None else shells
    assert b"\r" not in printed
    assert printed == check_shells.shell_script(named).encode("utf-8")
    assert printed.endswith(b'\nexit "$failed"\n')
    assert f"\nfor shell in {' '.join(named)}; do\n".encode() in printed
