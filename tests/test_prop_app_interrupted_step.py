"""K's result names the step that Ctrl+C interrupted, whatever the way it came.

Ctrl+C can reach key setup four ways: while the terminal is handed over, as
a KeyboardInterrupt from a step, as a step's interrupted exit status, or as a
Ctrl+C counted while a step runs (that step then exits with any status). It
can come before the first step, during ssh-keygen, between ssh-keygen and the
install, during the install or during the login test. Whatever the
combination, the result says which step it was, and no later step runs.

No real ssh-keygen, SSH or key is used: `run_native` is replaced by a recorder.
"""

import base64
import signal
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import OptionList, RadioButton

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))

CREATING = "Key setup interrupted while creating the key; nothing was installed."
BEFORE_INSTALL = "Key setup interrupted before the install; nothing was installed."
DURING_INSTALL = "Key setup interrupted during the install; login was not tested."
DURING_TEST = (
    "The key was installed, but the login test was interrupted. "
    "The key was not saved as this machine's key."
)
# The statuses a native tool exits with when Ctrl+C ended it.
INTERRUPTED_STATUSES = (-signal.SIGINT, 0xC000013A, 0xFFFFFFFF)
STEPS = ("keygen", "install", "test")


def public_line(seed: int, comment: str) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return f"ssh-ed25519 {base64.b64encode(data).decode()} {comment}"


def press_ctrl_c() -> None:
    """Deliver Ctrl+C to Workbench as the console does: to its SIGINT handler."""
    signal.getsignal(signal.SIGINT)(signal.SIGINT, None)


def step_of(arguments: list[str]) -> str:
    if arguments[0] == KEYGEN:
        return "keygen"
    return "test" if arguments[-1] == "exit" else "install"


class Recorder:
    """Records each handed-off command and interrupts the chosen step the
    chosen way; ssh-keygen writes a fictional key pair."""

    def __init__(self, step: str | None, how: str, status: int) -> None:
        self.step = step
        self.how = how
        self.status = status
        self.calls: list[str] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        step = step_of(arguments)
        self.calls.append(step)
        if step == "keygen":
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            Path(f"{private}.pub").write_text(
                public_line(9, "ssh-workbench-box") + "\n", encoding="ascii"
            )
        if step != self.step:
            return 0
        if self.how == "raise":
            raise KeyboardInterrupt
        if self.how == "count":
            press_ctrl_c()
        return self.status


# Where Ctrl+C comes, and for a step, how: a KeyboardInterrupt from the step,
# an interrupted exit status, or a counted Ctrl+C after which the step exits
# with any status.
interruptions = st.one_of(
    st.tuples(st.sampled_from(STEPS), st.just("raise"), st.just(0)),
    st.tuples(st.sampled_from(["handoff", "between"]), st.just("count"), st.just(0)),
    st.tuples(
        st.sampled_from(STEPS), st.just("status"), st.sampled_from(INTERRUPTED_STATUSES)
    ),
    st.tuples(
        st.sampled_from(STEPS),
        st.just("count"),
        st.one_of(st.integers(0, 255), st.sampled_from(INTERRUPTED_STATUSES)),
    ),
)


def expected(create: bool, point: str) -> tuple[str, list[str]]:
    """The result message and the steps that ran."""
    before = ["keygen"] if create else []
    if point == "handoff":
        return (CREATING if create else BEFORE_INSTALL), []
    if point == "keygen":
        return CREATING, ["keygen"]
    if point == "between":
        return BEFORE_INSTALL, before
    if point == "install":
        return DURING_INSTALL, [*before, "install"]
    return DURING_TEST, [*before, "install", "test"]


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


# The key option first: 2 creates a new key, 0 and 1 are existing keys.
round_ = st.tuples(st.sampled_from([2, 0, 1]), st.booleans(), interruptions)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(rounds=st.lists(round_, min_size=1, max_size=3))
async def test_the_result_names_the_step_ctrl_c_interrupted(
    rounds: list[tuple[int, bool, tuple[str, str, int]]],
) -> None:
    """Each round is one K: the key option (0 and 1 are existing keys, 2
    creates a new one), whether the target runs Windows, and the interruption.
    The rounds run one after another in one app."""
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        (folder / "id_a.pub").write_text(public_line(1, "a") + "\n", "ascii")
        (folder / "id_b.pub").write_text(public_line(2, "b") + "\n", "ascii")
        new_key = folder / "id_ed25519_box"
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines((BOX,))
        path.write_text(text, encoding="utf-8")
        # The round being run: its interruption point and its recorder.
        current: dict[str, object] = {"point": None}
        handed_back: list[bool] = []

        def find_ssh() -> str:
            if current["point"] == "between":
                press_ctrl_c()
            return SSH

        def suspend(driver: HeadlessDriver) -> None:
            if current["point"] == "handoff":
                press_ctrl_c()

        def native(arguments: list[str], name: str = "SSH") -> int:
            recorder = current["recorder"]
            assert isinstance(recorder, Recorder)
            return recorder(arguments, name)

        patch.setattr(app_module, "run_native", native)
        patch.setattr(app_module, "find_ssh", find_ssh)
        patch.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        patch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        patch.setattr(HeadlessDriver, "suspend_application_mode", suspend)
        patch.setattr(
            HeadlessDriver,
            "resume_application_mode",
            lambda self: handed_back.append(True),
        )
        app = SSHWorkbenchApp((BOX,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            for number, (choice, windows, interruption) in enumerate(rounds):
                create = choice == 2
                point, how, status = interruption
                if point == "keygen" and not create:
                    point = "handoff"
                recorder = Recorder(point if point in STEPS else None, how, status)
                current["point"] = point
                current["recorder"] = recorder
                message, steps = expected(create, point)
                await pilot.press("k")
                await wait_for(
                    pilot,
                    lambda: isinstance(app.screen, KeySetup) and app.screen.is_mounted,
                )
                screen = app.screen
                options = screen.query_one(OptionList)
                await wait_for(pilot, lambda: options.highlighted == 0)
                options.highlighted = choice
                await wait_for(pilot, lambda: options.highlighted == choice)
                screen.query_one("#system-windows", RadioButton).value = windows
                await pilot.press("enter")
                # Key setup shows its result in the same call that hands the
                # terminal back.
                await wait_for(pilot, lambda: len(handed_back) == number + 1)
                assert connection_status(app) == f"{message} Machine 1: box"
                assert recorder.calls == steps
                assert path.read_text(encoding="utf-8") == text
                if point == "handoff":
                    assert not new_key.exists()
                # The next round offers a new key again.
                new_key.unlink(missing_ok=True)
                new_key.with_name("id_ed25519_box.pub").unlink(missing_ok=True)
