"""Properties: Ctrl+C during key setup reads as an interruption and stops it.

K's handed-off steps (ssh-keygen when a new key is chosen, the install, the
login test) run in order while each exits 0. The first step that ends another
way decides the result:
- an exit status only Ctrl+C leaves (ssh.interrupted), or a Ctrl+C that reached
  Workbench while the step ran or before it started, is an interruption,
  whatever the step's own status: Windows tools can exit 0 or 255 after one;
- any other nonzero status is a failure that names the status.
No later step starts, the machine file changes only when login works, and a
Ctrl+C in one key setup never decides a later one.

Each example runs several key setups in one app, one fresh machine each, and
starts each through the picker's result callback: the picker is not under
test, and a headless app costs most of this file's time. Nothing real runs:
the native runner, the SSH lookups and the status checker are substituted,
and every example gets its own temporary folder.
"""

import asyncio
import base64
import contextlib
import importlib
import signal
import socket
import struct
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from external_boundaries import EXTERNAL_BOUNDARIES
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, read_machines
from ssh_workbench.forms import KeyChoice, KeyPlan

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
# Statuses only Ctrl+C leaves: POSIX SIGINT, STATUS_CONTROL_C_EXIT and -1.
CTRL_C_STATUSES = (-signal.SIGINT, 0xC000013A, 0xFFFFFFFF)
MOST_SETUPS = 6
MACHINES = tuple(
    Machine(f"box{number}", f"Box {number}", user="dev", addresses=("192.0.2.60",))
    for number in range(1, MOST_SETUPS + 1)
)

statuses = st.one_of(
    st.just(0),
    st.sampled_from([1, 2, 130, 255, *CTRL_C_STATUSES]),
    st.integers(-(2**31), 2**32 - 1),
)
step_statuses = st.fixed_dictionaries(
    {"keygen": statuses, "install": statuses, "test": statuses}
)
# Where a Ctrl+C reaches Workbench: during a step, or between ssh-keygen and
# the install, while Workbench looks SSH up.
ctrl_c_points = st.sampled_from(["keygen", "before-install", "install", "test"])


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


def press_ctrl_c() -> None:
    """Deliver Ctrl+C to Workbench as the console does: to its SIGINT handler."""
    signal.getsignal(signal.SIGINT)(signal.SIGINT, None)


class Native:
    """Records each handed-off step; ssh-keygen writes a fictional key pair."""

    def __init__(self) -> None:
        self.codes: dict[str, int] = {}
        self.ctrl_c: str | None = None
        self.steps: list[str] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        if arguments[0] == KEYGEN:
            step = "keygen"
        else:
            step = "test" if arguments[-1] == "exit" else "install"
        self.steps.append(step)
        if step == self.ctrl_c:
            press_ctrl_c()
        if step == "keygen":
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            Path(f"{private}.pub").write_text(
                f"ssh-ed25519 {blob(9)} new\n", encoding="ascii"
            )
        return self.codes[step]

    def find_ssh(self) -> str:
        if self.ctrl_c == "before-install":
            press_ctrl_c()
        return SSH


class ClosedPorts:
    def resolve_alias(self, alias: str) -> None:
        return None

    def port_open(self, host: str, port: int) -> bool:
        return False


Setup = tuple[bool, dict[str, int], str | None]


def expected(setup: Setup) -> tuple[list[str], str, int | None]:
    """The steps that run and the outcome: works, interrupted or failed."""
    create, codes, ctrl_c = setup
    ran: list[str] = []
    for step in ["keygen", "install", "test"] if create else ["install", "test"]:
        if step == "install" and ctrl_c == "before-install":
            return ran, "interrupted", None
        ran.append(step)
        if ctrl_c == step or codes[step] in CTRL_C_STATUSES:
            return ran, "interrupted", None
        if codes[step] != 0:
            return ran, "failed", codes[step]
    return ran, "works", None


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status").message


def unexpected(*args: object, **kwargs: object) -> None:
    raise AssertionError("Key setup attempted an external action")


async def key_setups(
    path: Path, text: str, folder: Path, native: Native, setups: list[Setup]
) -> list[tuple[list[str], str]]:
    results = []
    app = SSHWorkbenchApp(
        MACHINES, config_path=path, file_text=text, checker=ClosedPorts()
    )
    async with app.run_test():
        with (
            mock.patch.object(socket.socket, "connect", unexpected),
            mock.patch.object(socket.socket, "connect_ex", unexpected),
        ):
            for number, (create, codes, ctrl_c) in enumerate(setups, 1):
                native.codes, native.ctrl_c, native.steps = codes, ctrl_c, []
                private = folder / (f"id_ed25519_box{number}" if create else "id_a")
                choice = KeyChoice(private, private.name, create)
                app._key_plan_chosen(f"box{number}", KeyPlan(choice, False))
                message = connection_status(app)
                assert message.endswith(f" Machine {number}: box{number}")
                results.append((native.steps, message))
    return results


def check(setups: list[Setup]) -> None:
    native = Native()
    with contextlib.ExitStack() as stack:
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        folder = base / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        (folder / "id_a.pub").write_text(f"ssh-ed25519 {blob(1)} a\n", "ascii")
        path = base / "machines.toml"
        text = format_machines(MACHINES)
        path.write_text(text, encoding="utf-8")
        for name in EXTERNAL_BOUNDARIES:
            owner, attribute = name.rsplit(".", 1)
            module = importlib.import_module(owner)
            if hasattr(module, attribute):
                stack.enter_context(mock.patch.object(module, attribute, unexpected))
        for target, name, value in (
            (app_module, "run_native", native),
            (app_module, "find_ssh", native.find_ssh),
            (keys, "find_ssh_keygen", lambda: KEYGEN),
            (HeadlessDriver, "can_suspend", property(lambda self: True)),
            (HeadlessDriver, "suspend_application_mode", lambda self: None),
            (HeadlessDriver, "resume_application_mode", lambda self: None),
        ):
            stack.enter_context(mock.patch.object(target, name, value))
        stack.enter_context(
            mock.patch.dict("os.environ", {"SSH_WORKBENCH_SSH_DIR": str(folder)})
        )
        results = asyncio.run(key_setups(path, text, folder, native, setups))
        saved = [machine.key for machine in read_machines(path)[0]]

    for number, (setup, (steps, message)) in enumerate(zip(setups, results), 1):
        ran, outcome, status = expected(setup)
        assert steps == ran, (number, message)
        if outcome == "works":
            assert message.startswith("Key login works."), (number, message)
            assert "The key is saved as this machine's key." in message
            assert saved[number - 1] is not None
            continue
        assert saved[number - 1] is None, (number, message)
        if outcome == "interrupted":
            assert "interrupted" in message, (number, message)
            assert "exited with status" not in message, (number, message)
        else:
            assert f"exited with status {status}" in message, (number, message)
            assert "interrupted" not in message, (number, message)


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=4)
@given(
    setups=st.lists(
        st.tuples(st.booleans(), step_statuses, st.none()),
        min_size=1,
        max_size=MOST_SETUPS,
    )
)
def test_a_status_only_ctrl_c_leaves_reads_as_an_interruption(
    setups: list[Setup],
) -> None:
    check(setups)


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=4)
@given(
    setups=st.lists(
        st.tuples(st.booleans(), step_statuses, st.none() | ctrl_c_points),
        min_size=1,
        max_size=MOST_SETUPS,
    )
)
def test_ctrl_c_reaching_workbench_interrupts_whatever_the_status(
    setups: list[Setup],
) -> None:
    check(setups)
