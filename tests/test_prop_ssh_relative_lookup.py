"""Properties: the SSH client is never one found through a relative PATH entry.

shutil.which returns a relative path when it finds the client through the
launch folder: a relative PATH entry, "." or an empty entry on every platform,
and the current directory itself on Windows. Workbench must then run the
client on the first absolute PATH entry that has one, or none at all.

No client is ever started: the process runner is substituted in every example.
"""

import contextlib
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import Machine

CLIENT = "ssh.exe" if sys.platform == "win32" else "ssh"
FOLDERS = 4
# Windows has no executable bit, so a client file there is always runnable.
CONTENTS = ["client", "none"] + ([] if sys.platform == "win32" else ["not-executable"])

# A PATH entry: an absolute folder, the same folder named relative to the
# launch folder, ".", "" (both the launch folder), or the launch folder named
# absolutely, which is a legitimate place for a client.
entries = st.one_of(
    st.tuples(st.sampled_from(["absolute", "relative"]), st.integers(0, FOLDERS - 1)),
    st.tuples(st.sampled_from(["dot", "empty", "launch-absolute"]), st.just(0)),
)


def fill(folder: Path, content: str) -> None:
    folder.mkdir()
    if content == "none":
        return
    client = folder / CLIENT
    client.write_bytes(b"")  # Never executed.
    client.chmod(0o755 if content == "client" else 0o644)


def path_entry(base: Path, kind: str, index: int) -> str:
    if kind == "absolute":
        return str(base / f"bin{index}")
    if kind == "relative":
        return os.path.join(os.pardir, f"bin{index}")
    if kind == "dot":
        return os.curdir
    if kind == "empty":
        return ""
    return str(base / "launch")


def expected_client(base: Path, path: list[tuple[str, int]]) -> str | None:
    """The first runnable client on an absolute PATH entry, resolved."""
    for kind, index in path:
        if kind in ("absolute", "launch-absolute"):
            folder = Path(path_entry(base, kind, index))
            client = folder / CLIENT
            if client.is_file() and os.access(client, os.X_OK):
                return str(client.resolve())
    return None


def launch() -> int:
    return ssh.launch_ssh(Machine("fictional", "Fictional", alias="fictional-host"))


@settings(max_examples=60)
@given(
    contents=st.lists(st.sampled_from(CONTENTS), min_size=FOLDERS, max_size=FOLDERS),
    launch_content=st.sampled_from(CONTENTS),
    path=st.lists(entries, max_size=7),
)
def test_the_client_is_the_first_on_an_absolute_path_entry(
    contents: list[str], launch_content: str, path: list[tuple[str, int]]
) -> None:
    with contextlib.ExitStack() as stack:
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for index, content in enumerate(contents):
            fill(base / f"bin{index}", content)
        fill(base / "launch", launch_content)
        stack.enter_context(contextlib.chdir(base / "launch"))
        environment = {
            "PATH": os.pathsep.join(path_entry(base, *entry) for entry in path)
        }
        stack.enter_context(mock.patch.dict(os.environ, environment))
        # Windows searches the launch folder first unless this is set.
        os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)
        run = mock.Mock(return_value=mock.Mock(returncode=0))
        stack.enter_context(mock.patch.object(ssh.subprocess, "run", run))
        expected = expected_client(base, path)

        if expected is None:
            with pytest.raises(ssh.SSHLaunchError, match="SSH not found"):
                launch()
            run.assert_not_called()
        else:
            assert launch() == 0
            assert run.call_args.args[0] == [expected, "--", "fictional-host"]
