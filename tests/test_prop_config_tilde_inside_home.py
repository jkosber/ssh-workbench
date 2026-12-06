"""Property: a key path starting with ~/ or ~\\ stays inside the home folder.

Workbench joins the rest of such a key to the home folder, and the export
writes it as given. Over any rest built from file names and the parts that
move or end a path (an empty part, `.` and `..`), joined by either separator,
the key is valid exactly when joining it to a home folder names a file in that
folder literally: lexical normalization, in either system's reading, leaves
the joined path unchanged. The machine file and the edit form agree. Fictional
values only.
"""

import ntpath
import posixpath

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import ConfigError, is_valid_key_path, validate_machine

KEY_RULE = (
    "expected an absolute path or one starting with ~/, "
    "without quotes, %, ${ or control characters"
)
POSIX_HOME = "/home/fictional"
WINDOWS_HOME = "C:\\Users\\fictional"
# No ":" (a drive is a separate rule), no "p" (".pub" is a separate rule).
NAMES = st.text(alphabet="abc019_-.", min_size=1, max_size=5)
PARTS = st.one_of(st.sampled_from(["", ".", ".."]), NAMES)
SEPARATORS = st.sampled_from(["/", "\\"])


@st.composite
def tilde_keys(draw: st.DrawFn) -> str:
    parts = draw(st.lists(PARTS, min_size=1, max_size=5))
    text = "~" + draw(SEPARATORS)
    for index, part in enumerate(parts):
        if index:
            text += draw(SEPARATORS)
        text += part
    return text


def stays_in_home(key: str) -> bool:
    rest = key[2:]
    posix = POSIX_HOME + "/" + rest.replace("\\", "/")
    windows = WINDOWS_HOME + "\\" + rest.replace("/", "\\")
    return posixpath.normpath(posix) == posix and ntpath.normpath(windows) == windows


@given(tilde_keys())
def test_a_tilde_key_is_valid_exactly_when_it_names_a_file_in_the_home_folder(
    key: str,
) -> None:
    expected = stays_in_home(key)

    assert is_valid_key_path(key) is expected

    table = {"id": "box", "name": "Box", "addresses": ["192.0.2.60"], "key": key}
    if expected:
        assert validate_machine(table, "machine").key == key
    else:
        try:
            validate_machine(table, "machine")
        except ConfigError as error:
            assert str(error) == f"machine.key: {KEY_RULE}"
        else:
            raise AssertionError(f"the form accepted {key!r}")
