"""Property: a key path that ends in `..` never loads.

A key that names only a root in either system's reading is rejected. A `..`
part directly after a root stays at that root on both systems (`/..` is `/`,
and `C:\\..` is `C:\\`), so a value made only of a root and `..`, `.` or empty
parts names only that root. The rule looked at the last part's name, and `..`
is a non-empty name. Fictional values only.
"""

import ntpath
import posixpath
from pathlib import PurePosixPath, PureWindowsPath

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import is_valid_key_path

SEPARATORS = st.sampled_from(["/", "\\"])
ROOTS = st.sampled_from(
    ["/", "//", "\\", "C:\\", "C:/", "z:\\", "\\\\server\\share\\", "//server/share/"]
)


@st.composite
def root_only_keys(draw: st.DrawFn) -> str:
    text = draw(ROOTS)
    parts = draw(st.lists(st.sampled_from(["", ".", ".."]), max_size=3))
    for part in [*parts, ".."]:
        text += part + draw(SEPARATORS)
    if draw(st.booleans()):
        text = text[:-1]
    return text


def names_only_a_root_somewhere(key: str) -> bool:
    return any(
        path.is_absolute() and flavor.splitroot(flavor.normpath(key))[2] == ""
        for flavor, path in (
            (posixpath, PurePosixPath(key)),
            (ntpath, PureWindowsPath(key)),
        )
    )


@given(root_only_keys())
def test_a_root_reached_through_dot_dot_is_not_a_key_path(key: str) -> None:
    if names_only_a_root_somewhere(key):
        assert is_valid_key_path(key) is False


def test_a_path_that_ends_in_dot_dot_after_folders_is_not_a_key_path() -> None:
    # It names a folder wherever it leads; `..` inside a path is still allowed.
    keys = ("/home/dev/.ssh/..", "/home/dev/.ssh/../", "/home/dev/../id_x")
    assert [is_valid_key_path(key) for key in keys] == [False, False, True]


def test_the_shrunk_examples_are_not_key_paths() -> None:
    assert [is_valid_key_path(key) for key in ("/..", "/../", "C:\\..")] == [
        False,
        False,
        False,
    ]
