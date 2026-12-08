"""Property: a key path that names only a filesystem root never loads.

K finds a machine key's public key by adding `.pub` to the path's last part,
and a root has none. Over any value built from a root (POSIX `/` runs, a
Windows drive root, a UNC share root, in either separator) followed by file
names, empty parts and `.` parts, the key is valid exactly when at least one
system reads it as absolute and every system that does reads a file name after
the root. The machine file and the edit form agree. `..` parts are left out
here; see tests/test_prop_config_root_dot_dot.py. Fictional values only.
"""

import ntpath
import posixpath
from pathlib import PurePosixPath, PureWindowsPath

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import ConfigError, is_valid_key_path, parse_machines

KEY_RULE = (
    "expected an absolute path or one starting with ~/, "
    "without quotes, %, ${ or control characters"
)
NAMES = st.text(alphabet="abc019_-.", min_size=1, max_size=5).filter(
    lambda name: name.strip(".")
)
SEPARATORS = st.sampled_from(["/", "\\"])


@st.composite
def roots(draw: st.DrawFn) -> str:
    kind = draw(st.sampled_from(["slashes", "drive", "unc"]))
    if kind == "slashes":
        return "".join(draw(st.lists(SEPARATORS, min_size=1, max_size=3)))
    if kind == "drive":
        return draw(st.sampled_from("CcZ")) + ":" + draw(SEPARATORS)
    server = draw(NAMES)
    share = draw(NAMES)
    first, second, third, fourth = (draw(SEPARATORS) for _ in range(4))
    return first + second + server + third + share + fourth


@st.composite
def rooted_keys(draw: st.DrawFn, parts: st.SearchStrategy[str]) -> str:
    text = draw(roots())
    for part in draw(st.lists(parts, max_size=4)):
        text += part + draw(SEPARATORS)
    if draw(st.booleans()):
        text += draw(NAMES)
    return text


def names_a_file(key: str) -> bool:
    readings = [
        flavor
        for flavor, path in (
            (posixpath, PurePosixPath(key)),
            (ntpath, PureWindowsPath(key)),
        )
        if path.is_absolute()
    ]
    # What is left after the drive and root, once "." and empty parts are gone.
    return bool(readings) and all(
        flavor.splitroot(flavor.normpath(key))[2] != "" for flavor in readings
    )


def toml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\") + '"'


@given(rooted_keys(st.one_of(st.sampled_from(["", "."]), NAMES)))
def test_a_rooted_key_is_valid_exactly_when_it_names_a_file(key: str) -> None:
    expected = names_a_file(key)

    assert is_valid_key_path(key) is expected

    text = (
        'schema_version = 2\n\n[[machines]]\nid = "box"\nname = "Box"\n'
        f'addresses = ["192.0.2.60"]\nkey = {toml_string(key)}\n'
    )
    if expected:
        assert [machine.key for machine in parse_machines(text)] == [key]
    else:
        try:
            parse_machines(text)
        except ConfigError as error:
            assert str(error) == f"machines[1].key: {KEY_RULE}"
        else:
            raise AssertionError(f"the machine file loaded {key!r}")
