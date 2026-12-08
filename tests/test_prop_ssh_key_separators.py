"""A home-relative key names the same file whichever separators it uses.

One machine file is shared between Windows and Linux, so `~/.ssh/id` and
`~\\.ssh\\id`, and any mix of the two, give SSH the same path below the home
folder, split into the same parts. Fictional values only.
"""

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import Machine

HOME = Path("/fictional-home")
# A file or folder name: never `.`, `..` or empty, and never a separator.
SEGMENT = st.tuples(
    st.sampled_from("aZ9_"),
    st.text(alphabet=st.sampled_from("aZ09_.-"), max_size=8),
).map("".join)
SEPARATOR = st.sampled_from(["/", "\\"])


@given(
    segments=st.lists(SEGMENT, min_size=1, max_size=4),
    separators=st.lists(SEPARATOR, min_size=4, max_size=4),
)
def test_a_home_key_splits_on_either_separator(
    segments: list[str], separators: list[str]
) -> None:
    if segments[-1].lower().endswith(".pub"):
        segments[-1] += "x"
    key = "~"
    for separator, segment in zip(separators, segments, strict=False):
        key += separator + segment
    machine = Machine("box", "Box", addresses=("192.0.2.10",), key=key)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "home", lambda: HOME)
        arguments = ssh.ssh_arguments(machine)
    assert arguments[arguments.index("-i") + 1] == str(HOME.joinpath(*segments))
