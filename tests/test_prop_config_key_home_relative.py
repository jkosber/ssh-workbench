"""A key accepted in the `~/` or `~\\` form stays inside the home folder.

One machine file is shared between Windows and Linux, so the part after the
tilde must name a file below the home folder under both path rules: it may
not start a second root (`~//etc/key`, `~/\\\\server\\share\\key`) or name a
drive (`~/C:\\other\\key`). Fictional values only.
"""

from pathlib import PurePosixPath, PureWindowsPath

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import is_valid_key_path

HOMES = (PurePosixPath("/home/fictional"), PureWindowsPath("C:\\Users\\fictional"))
TILDES = st.sampled_from(["~/", "~\\"])
# Roots, drives and UNC prefixes on either platform, then ordinary text.
STARTS = st.sampled_from(
    [
        "",
        "/",
        "\\",
        "//",
        "\\\\",
        "C:",
        "c:\\",
        "D:/",
        "\\\\host\\share\\",
        "//host/share/",
    ]
)
REST = st.text(alphabet=st.sampled_from(list("aZ09_-.:/\\~ C")), max_size=10)
# A file or folder name: never `.`, `..` or empty, and never a separator.
SEGMENT = st.tuples(
    st.sampled_from("aZ9_"),
    st.text(alphabet=st.sampled_from("aZ09_.-"), max_size=8),
).map("".join)


@given(tilde=TILDES, start=STARTS, rest=REST)
def test_an_accepted_home_key_has_no_root_or_drive(
    tilde: str, start: str, rest: str
) -> None:
    key = tilde + start + rest
    if not is_valid_key_path(key):
        return
    tail = key[2:]
    assert PurePosixPath(tail).root == ""
    assert PureWindowsPath(tail).anchor == ""
    for home in HOMES:
        assert (home / tail).is_relative_to(home), home / tail


@given(
    tilde=TILDES,
    segments=st.lists(SEGMENT, min_size=1, max_size=4),
    separators=st.lists(st.sampled_from(["/", "\\"]), min_size=3, max_size=3),
)
def test_a_plain_home_key_is_accepted(
    tilde: str, segments: list[str], separators: list[str]
) -> None:
    if segments[-1].lower().endswith(".pub"):
        segments[-1] += "x"
    key = tilde + segments[0]
    for separator, segment in zip(separators, segments[1:], strict=False):
        key += separator + segment
    assert is_valid_key_path(key)
