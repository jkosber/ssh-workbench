"""Properties of `identity_paths` over any IdentityFile values `ssh -G` prints.

A value names a key file: `~/` or `~\\` from the SSH folder's parent, or an
absolute path. A name with a real `.pub` suffix stands for the key without
it. No value, whatever its last part (`.pub`, `..pub`, a root, `.`), makes
the reader raise, and every key it returns has a file name. Pure: no file is
read.
"""

import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.keys import identity_paths

FOLDER = Path.cwd().anchor + "fictional"
# Last parts around the `.pub` rule: alone, after dots, doubled, with a space.
PARTS = st.sampled_from(
    (
        "id_x",
        "id_x.pub",
        ".pub",
        "..pub",
        "...pub",
        "id_x.pub.pub",
        ".pub.pub",
        " .pub",
        "a b.pub",
        ".hidden",
        ".",
        "..",
        "",
        "%h",
        "${HOME}",
    )
) | st.text(alphabet="ab.pu \\/", max_size=6)
PREFIXES = st.sampled_from(("~/", "~\\", Path.cwd().anchor, "", "id/", "~"))
SEPARATORS = st.sampled_from(("/", "\\", "//"))
VALUES = st.builds(
    lambda prefix, separator, parts: prefix + separator.join(parts),
    PREFIXES,
    SEPARATORS,
    st.lists(PARTS, max_size=3),
)


def named_path(value: str, folder: Path) -> Path | None:
    """Where the value points, or None for a value the reader skips."""
    if "%" in value or "${" in value:
        return None
    if value.startswith(("~/", "~\\")):
        return folder.parent.joinpath(*re.split(r"[\\/]+", value[2:]))
    if Path(value).is_absolute():
        return Path(value)
    return None


def key_of(path: Path) -> Path:
    """The key a path names: `x.pub` stands for `x` when `.pub` is a suffix."""
    if path.suffix == ".pub":
        return path.parent / path.name[: -len(".pub")]
    return path


@given(st.lists(VALUES, max_size=6))
def test_identity_paths_returns_each_named_key_once_and_never_raises(
    values: list[str],
) -> None:
    folder = Path(FOLDER) / "home" / ".ssh"

    try:
        paths = identity_paths(values, folder)
    except ValueError as error:
        pytest.fail(f"identity_paths raised {error!r} for {values!r}")

    expected: list[Path] = []
    for value in values:
        path = named_path(value, folder)
        if path is None:
            continue
        key = key_of(path)
        if key.name and key not in expected:
            expected.append(key)
    assert paths == expected
    assert all(path.name for path in paths)
    assert len(set(paths)) == len(paths)
