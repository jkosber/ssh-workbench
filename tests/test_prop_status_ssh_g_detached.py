"""ssh -G never runs in Workbench's terminal session.

`ssh -G` evaluates the whole SSH config, `Match exec` included, and the
commands it starts must not draw over the TUI. For every alias the loader
accepts, with or without an SSH folder override, through either entry point,
the process starts detached: on POSIX in a session of its own, on Windows with
a hidden console. The second property runs a fictional local `ssh` that
starts a child the way a `Match exec` line does, and checks the child's
session.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import status
from ssh_workbench.status import AliasTarget, StatusChecker, resolve_alias

G_OUTPUT = "hostname 192.0.2.40\nport 2222\nproxycommand none\nproxyjump none\n"
DETACHED = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32"
    else {"start_new_session": True}
)
FICTIONAL = Path(tempfile.gettempdir()) / "ssh-workbench-fictional"
ALIASES = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,40}", fullmatch=True)


class Finished:
    """A Popen stand-in for an ssh -G that has already exited."""

    def __init__(self, outcome: subprocess.CompletedProcess[str]) -> None:
        self.args = outcome.args
        self.returncode = outcome.returncode
        self.output = outcome.stdout
        self.timeouts: list[float | None] = []

    def __enter__(self) -> Finished:
        return self

    def __exit__(self, *details: object) -> None:
        pass

    def communicate(
        self, input: str | None = None, timeout: float | None = None
    ) -> tuple[str, None]:
        self.timeouts.append(timeout)
        return self.output, None

    def poll(self) -> int:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode


@given(
    alias=ALIASES,
    override=st.booleans(),
    through_checker=st.booleans(),
    timeout=st.floats(min_value=0.1, max_value=60.0),
    exit_code=st.sampled_from([0, 1, 255]),
)
def test_every_ssh_g_run_starts_detached_without_a_shell_or_input(
    alias: str,
    override: bool,
    through_checker: bool,
    timeout: float,
    exit_code: int,
) -> None:
    run = Mock(
        return_value=Finished(subprocess.CompletedProcess([], exit_code, G_OUTPUT))
    )
    # Neither path is created: the substituted run never reads them.
    with pytest.MonkeyPatch.context() as mp:
        if override:
            mp.setenv("SSH_WORKBENCH_SSH_DIR", str(FICTIONAL / "fictional-ssh"))
        else:
            mp.delenv("SSH_WORKBENCH_SSH_DIR", raising=False)
        mp.setattr(status, "find_ssh", lambda: str(FICTIONAL / "ssh"))
        mp.setattr(status.subprocess, "Popen", run)
        if through_checker:
            StatusChecker().resolve_alias(alias)
        else:
            resolve_alias(alias, timeout=timeout)

    run.assert_called_once()
    arguments, options = run.call_args.args[0], run.call_args.kwargs
    assert arguments[:2] == [str(FICTIONAL / "ssh"), "-G"]
    assert arguments[-2:] == ["--", alias]
    assert {key: options.get(key) for key in DETACHED} == DETACHED
    assert options["shell"] is False
    assert options["stdin"] == subprocess.DEVNULL
    assert "preexec_fn" not in options


FAKE_SSH = """#!{python}
import os
import subprocess
import sys

# Like a Match exec line: ssh starts a command, which reports its session.
probe = subprocess.run(
    [sys.executable, "-c", "import os; print(os.getsid(0))"],
    stdout=subprocess.PIPE,
    text=True,
    check=True,
)
print("hostname 192.0.2.40")
print("port {port}")
print("user " + "-".join((probe.stdout.strip(), str(os.getsid(0)), str(os.getpid()))))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sessions")
@settings(max_examples=10)
@given(alias=ALIASES, port=st.integers(min_value=1, max_value=65535))
def test_match_exec_child_of_ssh_g_is_outside_the_tui_session(
    alias: str, port: int
) -> None:
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        ssh = Path(tmp) / "ssh"
        ssh.write_text(FAKE_SSH.format(python=sys.executable, port=port))
        ssh.chmod(0o700)
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(Path(tmp) / "fictional-ssh"))
        mp.setattr(status, "find_ssh", lambda: str(ssh))
        target = resolve_alias(alias)

    assert isinstance(target, AliasTarget)
    assert (target.host, target.port) == ("192.0.2.40", port)
    child_session, ssh_session, ssh_pid = (int(n) for n in target.user.split("-"))
    assert child_session != os.getsid(0)
    assert ssh_session == ssh_pid
    assert child_session == ssh_session
