"""K's handoff lines when stdout fails in any way, at any of them.

While the terminal is handed over, K prints up to three informational lines.
For any error a write or flush to stdout can raise (an `OSError` of any kind,
or the `ValueError` of a closed stream), from any of the writes on, K
still runs each of its steps, reports the same result as with a working
stdout, and Workbench takes the terminal back. Each example runs K once or
twice in one app, on a machine's own key or on a machine without one.
Textual's suspend points stdout at `sys.__stdout__`, so a failing stream
stands in for it. Everything is fictional and substituted: no real ssh,
ssh-keygen, key, SSH folder or machine file.
"""

import base64
import errno
import struct
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
CREATING = "SSH Workbench: creating the key; ssh-keygen asks for a passphrase."
INSTALLING = "SSH Workbench: installing the key; SSH may ask for the password."
TESTING = "SSH Workbench: testing key-only login."
ERRORS = (
    lambda: OSError(errno.EIO, "Input/output error"),
    lambda: BrokenPipeError(errno.EPIPE, "Broken pipe"),
    lambda: ConnectionResetError(errno.ECONNRESET, "Connection reset by peer"),
    lambda: PermissionError(errno.EACCES, "Permission denied"),
    lambda: OSError(errno.ENOSPC, "No space left on device"),
    lambda: BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"),
    lambda: ValueError("I/O operation on closed file."),
)
# A run prints at most three lines, each as two writes: the text, then "\n".
WRITES = 6


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


OWN = PublicKey("ssh-ed25519", blob(3), "keyed")
CREATED = PublicKey("ssh-ed25519", blob(9), "created")


class Native:
    """Records each handed-off command; ssh-keygen writes a fictional key pair."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    @staticmethod
    def step(arguments: list[str]) -> str:
        if arguments[0] == KEYGEN:
            return "keygen"
        return "test" if arguments[-1] == "exit" else "install"

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        if self.step(arguments) == "keygen":
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            Path(f"{private}.pub").write_text(CREATED.line + "\n", encoding="ascii")
        return 0


class FlakyStdout:
    """A stream whose writes from number `failing` on, and every flush when
    `flush_fails`, raise `error`; it keeps every text it was given."""

    encoding = "utf-8"
    errors = "strict"

    def __init__(self, error: Exception, failing: int, flush_fails: bool) -> None:
        self.error = error
        self.failing = failing
        self.flush_fails = flush_fails
        self.attempted: list[str] = []

    def write(self, text: str) -> int:
        self.attempted.append(text)
        if len(self.attempted) > self.failing:
            raise self.error
        return len(text)

    def flush(self) -> None:
        if self.flush_fails:
            raise self.error

    def isatty(self) -> bool:
        return False


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


FAILURE = st.tuples(
    st.integers(0, len(ERRORS) - 1),
    # The first write that fails; WRITES fails none.
    st.integers(0, WRITES),
    st.booleans(),
)
# Each run: K on the machine with its own key, or on the next machine without one.
RUNS = st.lists(st.tuples(st.booleans(), FAILURE), min_size=1, max_size=2)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(RUNS)
async def test_k_runs_every_step_and_resumes_whatever_stdout_raises(
    runs: list[tuple[bool, tuple[int, int, bool]]],
) -> None:
    native = Native()
    events: list[str] = []
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as mp:
        root = Path(name)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        (root / "keys").mkdir()
        own = root / "keys" / "id_keyed"
        Path(f"{own}.pub").write_text(OWN.line + "\n", "ascii")
        machines = (
            Machine("keyed", "Keyed", addresses=("192.0.2.61",), key=str(own)),
            *(
                Machine(f"box{n}", f"Box {n}", user="dev", addresses=(f"192.0.2.7{n}",))
                for n in range(3)
            ),
        )
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        mp.setattr(app_module, "run_native", native)
        mp.setattr(app_module, "find_ssh", lambda: SSH)
        mp.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        mp.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        mp.setattr(
            HeadlessDriver,
            "suspend_application_mode",
            lambda self: events.append("suspend"),
        )
        mp.setattr(
            HeadlessDriver,
            "resume_application_mode",
            lambda self: events.append("resume"),
        )
        app = SSHWorkbenchApp(machines, config_path=path, file_text=text)
        escaped: Exception | None = None
        try:
            async with app.run_test() as pilot:
                boxes = 0
                for own_key, (error, failing, flush_fails) in runs:
                    target = 0 if own_key else 1 + boxes
                    boxes += not own_key
                    while app._selected_index() != target:
                        key = "down" if app._selected_index() < target else "up"
                        before = app._selected_index()
                        await pilot.press(key)
                        await wait_for(pilot, lambda: app._selected_index() != before)
                    # A box takes the first choice: Create while the SSH folder
                    # holds no key, else the first key there.
                    creates = not own_key and not list(folder.glob("*.pub"))
                    calls, handoffs = len(native.calls), len(events)
                    await pilot.press("k")
                    await wait_for(pilot, lambda: showing(app, KeySetup))
                    stream = FlakyStdout(ERRORS[error](), failing, flush_fails)
                    mp.setattr(sys, "__stdout__", stream)
                    await pilot.press("enter")
                    await wait_for(
                        pilot,
                        lambda: (
                            app.return_code is not None
                            or (
                                len(events) > handoffs
                                and not app._rebuilding
                                and f"Machine {target + 1}:" in connection_status(app)
                            )
                        ),
                    )
                    if app.return_code is not None:
                        break
                    assert events[handoffs:] == ["suspend", "resume"]
                    steps = [Native.step(call) for call in native.calls[calls:]]
                    lines = [part for part in stream.attempted if part != "\n"]
                    saved = (
                        "" if own_key else " The key is saved as this machine's key."
                    )
                    assert connection_status(app) == (
                        f"Key login works.{saved} Machine {target + 1}: "
                        f"{machines[target].id}"
                    )
                    if creates:
                        assert steps == ["keygen", "install", "test"]
                        assert lines == [CREATING, INSTALLING, TESTING]
                    else:
                        assert steps == ["install", "test"]
                        assert lines == [INSTALLING, TESTING]
        except (OSError, ValueError) as error:
            # What the app raised, re-raised as the test leaves it; a timeout
            # of the test's own waits is not one.
            if isinstance(error, TimeoutError):
                raise
            escaped = error
    # No stdout error ended the app, and every handoff gave the terminal back.
    assert (escaped, app.return_code) == (None, None)
    assert events.count("suspend") == events.count("resume")
