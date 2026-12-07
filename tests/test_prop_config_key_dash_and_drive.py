"""Properties: a key path never starts with `-`, and a `~` key holds no drive part.

docs/architecture.md promises that no value can start like an option and that
the key rules keep the rest of a `~/` or `~\\` key inside the home folder: no
second root or drive. `ntpath` reads any character before a colon as a drive,
so `-:/id_x` counted as an absolute Windows path, and `Path.joinpath` starts
again at a drive-qualified part further on, so `~/.ssh/D:id_x` expanded to
`D:id_x` on Windows. The Windows home here is a PureWindowsPath, which joins
as `Path.home()` does on Windows. Fictional values only.
"""

from pathlib import Path, PureWindowsPath
from unittest import mock

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import ConfigError, is_valid_key_path, parse_machines

KEY_RULE = (
    "expected an absolute path or one starting with ~/, "
    "without quotes, %, ${ or control characters"
)
WINDOWS_HOME = PureWindowsPath("C:/Users/dev")
SEPARATORS = st.sampled_from(["/", "\\"])


def machine_file(key: str) -> str:
    escaped = key.replace("\\", "\\\\")
    return (
        'schema_version = 2\n\n[[machines]]\nid = "box"\nname = "Box"\n'
        f'addresses = ["192.0.2.60"]\nkey = "{escaped}"\n'
    )


def assert_refused(key: str) -> None:
    assert is_valid_key_path(key) is False
    with pytest.raises(ConfigError) as error:
        parse_machines(machine_file(key))
    assert str(error.value) == f"machines[1].key: {KEY_RULE}"


@st.composite
def tilde_keys(draw: st.DrawFn) -> str:
    key = draw(st.sampled_from(["~/", "~\\"]))
    parts = draw(
        st.lists(
            st.text(alphabet="a.:D", min_size=1, max_size=4), min_size=1, max_size=4
        )
    )
    for index, part in enumerate(parts):
        key += (draw(SEPARATORS) if index else "") + part
    return key


@given(st.text(alphabet="~/\\a.C:-", max_size=6))
def test_a_key_path_never_starts_with_a_dash(rest: str) -> None:
    assert is_valid_key_path("-" + rest) is False


@pytest.mark.parametrize("key", ["-:/id_x", "-:\\id_x", "-:/-"])
def test_a_key_behind_a_dash_drive_does_not_load(key: str) -> None:
    assert_refused(key)


@pytest.mark.parametrize(
    "key",
    ["~/.ssh/D:id_x", "~/keys/D:id_fictional", "~\\keys\\d:id_x", "~/a/a:", "~/:/.:"],
)
def test_a_tilde_key_with_a_drive_part_does_not_load(key: str) -> None:
    assert_refused(key)


@given(tilde_keys())
def test_an_accepted_tilde_key_expands_inside_the_windows_home(key: str) -> None:
    assume(is_valid_key_path(key))
    with mock.patch.object(Path, "home", return_value=WINDOWS_HOME):
        expanded = PureWindowsPath(ssh.key_argument(key))

    assert expanded.drive == "C:", str(expanded)
    assert expanded.is_relative_to(WINDOWS_HOME), str(expanded)


def test_a_colon_later_in_a_part_stays_a_file_name() -> None:
    (machine,) = parse_machines(machine_file("~/.ssh/id:work"))
    assert machine.key == "~/.ssh/id:work"
    with mock.patch.object(Path, "home", return_value=WINDOWS_HOME):
        assert ssh.key_argument(machine.key) == "C:\\Users\\dev\\.ssh\\id:work"
