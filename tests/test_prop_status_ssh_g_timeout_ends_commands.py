"""When ssh -G times out, the Match exec commands it started end with it
(roadmap backlog, from Task 21).

A fictional local `ssh` stands in for OpenSSH: like ssh running a `Match exec`
line, it waits for a command that hangs. After resolve_alias gives up at its
timeout, that command is gone too, and so is any process the command started.
On POSIX the commands are Python children that record their process IDs and
sleep. On Windows a fictional `ssh.cmd` starts Python, which starts a sleeper
that holds a file open; once the sleeper has ended, the file can be removed. No
real SSH config, ssh binary or network is used.
"""

import os
import signal
import sys
import tempfile
import time
from pathlib import Path

import pytest

from ssh_workbench import status
from ssh_workbench.status import resolve_alias

FAKE_SSH = """#!{python}
import subprocess, sys
command = [{python!r}, {hang!r}, {depth!r}]
if {through_shell!r}:
    # OpenSSH runs a Match exec command through the user's shell.
    command = ["/bin/sh", "-c", " ".join(command)]
subprocess.run(command, check=False)
print("hostname 192.0.2.40")
print("port 22")
"""
# Records its process ID, starts a child of its own while depth is above 0,
# then sleeps.
HANG = """
import os, subprocess, sys, time
from pathlib import Path
here = Path(__file__).parent
depth = int(sys.argv[1])
(here / f"pid-{depth}.tmp").write_text(str(os.getpid()))
(here / f"pid-{depth}.tmp").replace(here / f"pid-{depth}")
if depth:
    subprocess.Popen([sys.executable, __file__, str(depth - 1)])
time.sleep(120)
"""


def running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        # Reaped since the signal check, unless the system has no /proc.
        return not Path("/proc/self").exists()
    except OSError:
        return True
    # A zombie waits only for its new parent to reap it.
    return fields[0] != "Z"


def started(here: Path, depth: int) -> list[int]:
    """The process IDs every command level recorded, waiting for the last."""
    deadline = time.monotonic() + 10
    while not (here / "pid-0").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    return [int((here / f"pid-{level}").read_text()) for level in range(depth + 1)]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.parametrize(
    ("through_shell", "depth"),
    [(False, 0), (True, 0), (False, 1)],
    ids=["command", "through the shell", "command with a child"],
)
def test_a_hanging_match_exec_command_ends_with_the_ssh_g_timeout(
    through_shell: bool, depth: int
) -> None:
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        here = Path(tmp)
        (here / "hang.py").write_text(HANG, encoding="utf-8")
        ssh = here / "ssh"
        ssh.write_text(
            FAKE_SSH.format(
                python=sys.executable,
                hang=str(here / "hang.py"),
                depth=str(depth),
                through_shell=through_shell,
            ),
            encoding="utf-8",
        )
        ssh.chmod(0o700)
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(here / "fictional-ssh"))
        mp.setattr(status, "find_ssh", lambda: str(ssh))

        target = resolve_alias("lab-host", timeout=2.0)

        # Every command level had started before the timeout.
        pids = started(here, depth)
        deadline = time.monotonic() + 10
        while any(map(running, pids)) and time.monotonic() < deadline:
            time.sleep(0.01)
        left = [pid for pid in pids if running(pid)]
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    assert target is None
    assert left == []


SSH_CMD = """@echo off
"{python}" "{spawner}" <NUL >NUL 2>NUL
echo hostname 192.0.2.40
echo port 22
"""
# Like a Match exec command: starts a sleeper and waits for it.
SPAWNER = """
import os, subprocess, sys
from pathlib import Path
here = Path(__file__).parent
(here / "spawner-pid").write_text(str(os.getpid()))
subprocess.run(
    [sys.executable, str(here / "sleeper.py")],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    check=False,
)
"""
# Holds a file open, which Windows will not remove while it is open.
SLEEPER = """
import os, time
from pathlib import Path
here = Path(__file__).parent
with open(here / "held", "w") as held:
    (here / "sleeper-pid.tmp").write_text(str(os.getpid()))
    (here / "sleeper-pid.tmp").replace(here / "sleeper-pid")
    time.sleep(120)
"""


def removable(path: Path) -> bool:
    """Removes the file, which Windows refuses while a process holds it open."""
    try:
        os.remove(path)
    except PermissionError:
        return False
    return True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job objects")
def test_a_hanging_match_exec_command_ends_with_the_ssh_g_timeout_on_windows() -> None:
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
        pytest.MonkeyPatch.context() as mp,
    ):
        here = Path(tmp)
        (here / "spawner.py").write_text(SPAWNER, encoding="utf-8")
        (here / "sleeper.py").write_text(SLEEPER, encoding="utf-8")
        ssh = here / "ssh.cmd"
        ssh.write_text(
            SSH_CMD.format(python=sys.executable, spawner=here / "spawner.py"),
            encoding="utf-8",
        )
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(here / "fictional-ssh"))
        mp.setattr(status, "find_ssh", lambda: str(ssh))

        started = time.monotonic()
        target = resolve_alias("lab-host", timeout=5.0)
        # Until the sleeper ends, it holds the output pipe it inherited, and
        # collecting ssh's output would wait for it.
        took = time.monotonic() - started

        # The sleeper had opened the file before the timeout.
        assert (here / "sleeper-pid").exists()
        deadline = time.monotonic() + 10
        while not removable(here / "held") and time.monotonic() < deadline:
            time.sleep(0.01)
        removed = not (here / "held").exists()
        if not removed:
            for name in ("sleeper-pid", "spawner-pid"):
                try:
                    os.kill(int((here / name).read_text()), signal.SIGTERM)
                except OSError, ValueError:
                    pass
    assert target is None
    # Well under the sleeper's 120 s, with room for a slow runner.
    assert took < 60, took
    assert removed
