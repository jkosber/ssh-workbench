"""Machine status: TCP port checks and SSH's own view of an alias.

This is Workbench's only network code. A check opens a TCP connection to the
SSH port and closes it at once: it sends nothing, logs in nowhere and uses no
ICMP. `resolve_alias` asks native SSH (`ssh -G`) where an alias points; it runs
only when the app asks, never on the status timer.
"""

import os
import re
import signal
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from functools import cache
from typing import Any

from ssh_workbench.config import Machine, is_valid_ssh_alias
from ssh_workbench.ssh import SSHLaunchError, find_ssh
from ssh_workbench.sshconfig import ssh_folder_override

# A Match exec command run by ssh -G must not draw over the TUI. On Windows,
# CREATE_NO_WINDOW gives ssh a hidden console that its children inherit; on
# POSIX, a new session has no controlling terminal.
_DETACHED: dict[str, object] = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32"
    else {"start_new_session": True}
)


class State(Enum):
    """Each state has a word and a distinct symbol, so shape carries the meaning
    and color is never needed. The checking symbol is the spinner's still frame."""

    CHECKING = ("checking", "▖")
    ONLINE = ("online", "●")
    OFFLINE = ("offline", "○")
    UNKNOWN = ("can't check", "◇")
    NOT_CHECKED = ("not checked", "·")
    NOT_FOUND = ("alias not found", "×")

    def __init__(self, word: str, symbol: str) -> None:
        self.word = word
        self.symbol = symbol


@dataclass(frozen=True)
class AliasTarget:
    host: str
    port: int
    proxied: bool
    # Recorded for rename suggestions; never displayed.
    user: str = ""
    # The keys SSH offers for the alias, as `ssh -G` prints them, for key setup.
    identity_files: tuple[str, ...] = ()
    identities_only: bool = False


@dataclass(frozen=True)
class MachineStatus:
    state: State
    # The direct address that answered; None for alias machines ("via alias").
    address: str | None = None
    reason: str | None = None


def port_open(host: str, port: int, timeout: float = 3.0) -> bool:
    """Whether a TCP connection to the port opens; the connection is closed unused."""
    try:
        connection = socket.create_connection((host, port), timeout=timeout)
    except OSError, UnicodeError:
        # UnicodeError: the IDNA codec rejects a name with an empty or
        # over-long label, which `ssh -G` can print, before any lookup.
        return False
    connection.close()
    return True


def resolve_alias(alias: str, timeout: float = 10.0) -> AliasTarget | None:
    """The host and port native SSH would use for an alias, or None.

    `ssh -G` evaluates the whole SSH config, including `Match exec` lines that
    run commands, so callers run it only at startup and on refresh. Its output
    is parsed, never shown.
    """
    if not is_valid_ssh_alias(alias):
        return None
    try:
        command = [find_ssh(), "-G"]
        override = ssh_folder_override()
        if override is not None:
            # OpenSSH resolves a relative Include in a -F file against the real
            # ~/.ssh, not this folder (https://man.openbsd.org/ssh_config): no
            # test or native check puts one in the file it passes here.
            command += ["-F", str(override / "config")]
        with subprocess.Popen(
            [*command, "--", alias],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            # On Windows a timeout still waits for every captured pipe to
            # close, and a Match exec child can hold stderr open; it is unread.
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            **_DETACHED,
        ) as process:
            job = _job_holding(process)
            try:
                output, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _end_ssh_g(process, job)
                raise
            except BaseException:
                # As subprocess.run does: ssh is not left running.
                process.kill()
                raise
            finally:
                _close_job(job)
    except SSHLaunchError, OSError, subprocess.SubprocessError:
        return None
    if process.returncode != 0:
        return None
    values: dict[str, str] = {}
    identity_files: list[str] = []
    for line in output.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() == "identityfile":
            identity_files.append(value.strip())
        values.setdefault(key.lower(), value.strip())
    host, port = values.get("hostname"), values.get("port", "")
    if not host or re.fullmatch(r"[0-9]{1,5}", port) is None:
        return None
    proxied = any(
        values.get(key, "none").lower() != "none"
        for key in ("proxyjump", "proxycommand")
    )
    return AliasTarget(
        host,
        int(port),
        proxied,
        values.get("user", ""),
        tuple(identity_files),
        values.get("identitiesonly", "no").lower() == "yes",
    )


# The rights AssignProcessToJobObject needs on the process.
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100


@cache
def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _job_holding(process: subprocess.Popen[str]) -> int | None:
    """On Windows, a Job object that ssh -G joins as soon as it starts, so the
    commands it starts join it too and a timeout can end them all. None on
    POSIX, for an ssh that has already ended, or when the job cannot be made
    or joined: a timeout then ends ssh alone. Closing the job ends nothing."""
    if sys.platform != "win32" or process.poll() is not None:
        return None
    try:
        kernel32 = _kernel32()
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        handle = kernel32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, process.pid
        )
        try:
            if handle and kernel32.AssignProcessToJobObject(job, handle):
                return job
        finally:
            if handle:
                kernel32.CloseHandle(handle)
        kernel32.CloseHandle(job)
    except OSError, AttributeError:
        pass
    return None


def _close_job(job: int | None) -> None:
    if job is not None:
        _kernel32().CloseHandle(job)


def _end_ssh_g(process: subprocess.Popen[str], job: int | None = None) -> None:
    """End ssh -G at its timeout and every Match exec command it started. On
    POSIX ssh -G leads a session of its own, so its process group holds those
    commands; on Windows its Job object does. Ending ssh alone would leave a
    hanging command running."""
    if sys.platform == "win32":
        if job is not None:
            _kernel32().TerminateJobObject(job, 1)
        # What subprocess.run does on a timeout: end ssh, then collect the
        # threads that read its output.
        process.kill()
        process.communicate()
        return
    try:
        # Before ssh is reaped, so the group's number cannot have been reused.
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        # The group is gone already or cannot be signalled: end ssh alone.
        process.kill()
    process.wait()


def check_machine(
    machine: Machine,
    target: AliasTarget | None,
    reachable: Callable[[str, int], bool],
) -> MachineStatus:
    """Direct machines: the first listed address that answers. Aliases: `target`."""
    if machine.alias is None:
        port = machine.port or 22
        for address in machine.addresses:
            if reachable(address, port):
                return MachineStatus(State.ONLINE, address=address)
        return MachineStatus(State.OFFLINE)
    if target is None:
        return MachineStatus(State.UNKNOWN, reason="SSH could not resolve the alias")
    if target.proxied:
        # A direct port test would say nothing about a route through a proxy.
        return MachineStatus(
            State.UNKNOWN, reason="the alias uses ProxyJump or ProxyCommand"
        )
    reached = reachable(target.host, target.port)
    return MachineStatus(State.ONLINE if reached else State.OFFLINE)


class StatusChecker:
    """The real boundary; tests give the app an object with these two methods."""

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        return resolve_alias(alias)

    def port_open(self, host: str, port: int) -> bool:
        return port_open(host, port)
