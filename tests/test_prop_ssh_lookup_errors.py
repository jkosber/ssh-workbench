"""Any OS error while looking up ssh or ssh-keygen becomes a launch error.

Key setup looks the tools up inside the terminal handoff, where only launch
errors are handled; another exception would escape it and leave the terminal
with SSH's settings. The lookup is drawn failing at each of its three steps:
the PATH search, the search of absolute PATH entries only, and resolving the
path found. Only fictional paths are used.
"""

import errno
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import ssh

TOOLS = st.sampled_from([(ssh.find_ssh, "SSH"), (ssh.find_ssh_keygen, "ssh-keygen")])
STEPS = st.sampled_from(["search", "absolute search", "resolve"])
ERRORS = st.builds(
    lambda kind, number, text, name: kind(number, text, name),
    st.sampled_from(
        [
            OSError,
            PermissionError,
            FileNotFoundError,
            NotADirectoryError,
            IsADirectoryError,
            TimeoutError,
            BlockingIOError,
        ]
    ),
    st.sampled_from(
        [errno.EACCES, errno.ENOENT, errno.ELOOP, errno.ENAMETOOLONG, errno.EIO]
    ),
    st.text(max_size=20),
    st.sampled_from(["/fictional/bin/ssh", "C:\\Fictional\\ssh.exe"]),
)
FOUND = os.path.join(os.path.abspath(os.sep), "fictional", "bin", "tool")


def failing_lookup(step: str, error: OSError):
    """A shutil and a Path whose lookup raises `error` at `step`."""

    def which(command: str) -> str:
        bare = os.path.dirname(command) == ""
        if step == "search" or (step == "absolute search" and not bare):
            raise error
        # A relative answer makes the lookup search absolute entries only.
        return "relative/tool" if step == "absolute search" else FOUND

    class Resolving(type(Path())):
        def resolve(self, strict: bool = False) -> Path:
            raise error

    return SimpleNamespace(which=which), Resolving


@given(TOOLS, STEPS, ERRORS)
def test_every_lookup_error_is_a_launch_error(tool, step: str, error: OSError) -> None:
    find, label = tool
    shutil, path = failing_lookup(step, error)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", os.path.dirname(FOUND))
        patch.setattr(ssh, "shutil", shutil)
        patch.setattr(ssh, "Path", path)
        try:
            find()
        except BaseException as caught:
            raised: BaseException | None = caught
        else:
            raised = None

    assert type(raised) is ssh.SSHLaunchError, repr(raised)
    # The fixed text only: the OS error's own text can name private paths.
    assert str(raised) == (
        f"Could not start {label}. Check its installation and executable permissions."
    )
    assert raised.__cause__ is None
    assert raised.__suppress_context__
