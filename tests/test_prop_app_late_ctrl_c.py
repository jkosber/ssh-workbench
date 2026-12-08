"""A Ctrl+C anywhere in K's handoff stops key setup and saves nothing.

K hands the terminal over once for ssh-keygen (for a new key), the install
and the login test. A Ctrl+C can reach Workbench while the terminal is being
handed over, during a step (which may still exit with any status, as Windows
tools can), between steps, or while the terminal is handed back, after a test
that exited 0. Wherever it lands, and whatever runs came before it in the
same session, no step starts after it, the result never says key login works,
and the machine file is unchanged.
"""

import base64
import signal
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import OptionList

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
STEPS = ("keygen", "install", "test")
# Where the Ctrl+C reaches Workbench: while the terminal is handed over or
# back, which every example covers, and one more moment drawn from the rest.
HANDOVERS = ("suspend", "resume")
OTHERS = ("keygen", "find_ssh", "install", "test")


def public_line(seed: int, comment: str) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return f"ssh-ed25519 {base64.b64encode(data).decode()} {comment}"


class Handoff:
    """The handed-off terminal: records each native step, and delivers one
    Ctrl+C to Workbench's SIGINT handler at the chosen moment."""

    def __init__(self) -> None:
        self.handed_over = False
        self.handbacks = 0
        self.arm("suspend", dict.fromkeys(STEPS, 0))

    def arm(self, moment: str, statuses: dict[str, int]) -> None:
        """Set up the next run."""
        self.moment = moment
        self.statuses = statuses
        self.steps: list[str] = []
        self.after_ctrl_c: list[str] = []
        self.pressed = False

    def ctrl_c(self, moment: str) -> None:
        if moment == self.moment and not self.pressed:
            self.pressed = True
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)

    def suspend(self) -> None:
        self.handed_over = True
        self.ctrl_c("suspend")

    def resume(self) -> None:
        self.ctrl_c("resume")
        self.handed_over = False
        self.handbacks += 1

    def find_ssh(self) -> str:
        if self.handed_over:
            self.ctrl_c("find_ssh")
        return SSH

    def run_native(self, arguments: list[str], name: str = "SSH") -> int:
        if arguments[0] == KEYGEN:
            step = "keygen"
        else:
            step = "test" if arguments[-1] == "exit" else "install"
        if self.pressed:
            self.after_ctrl_c.append(step)
        self.steps.append(step)
        self.ctrl_c(step)
        if step == "keygen":
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            Path(f"{private}.pub").write_text(
                public_line(9, "ssh-workbench-box") + "\n", encoding="ascii"
            )
        return self.statuses[step]


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status").message


async def choose(app: SSHWorkbenchApp, pilot, create: bool) -> None:
    await wait_for(pilot, lambda: len(app.screen_stack) == 1)
    await pilot.press("k")
    await wait_for(pilot, lambda: showing(app, KeySetup))
    options = app.screen.query_one(OptionList)
    await wait_for(pilot, lambda: options.highlighted == 0)
    # The options: id_a.pub, id_b.pub, then Create a new key.
    if create:
        for index in (1, 2):
            await pilot.press("down")
            await wait_for(pilot, lambda: options.highlighted == index)
    await pilot.press("enter")


STATUSES = st.fixed_dictionaries(
    {step: st.sampled_from([0, 0, 1, 255]) for step in STEPS}
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=1 if GATE else settings.default.max_examples)
@given(
    moments=st.sampled_from(OTHERS).flatmap(
        lambda other: st.permutations((*HANDOVERS, other))
    ),
    runs=st.lists(st.tuples(st.booleans(), STATUSES), min_size=3, max_size=3),
)
async def test_a_ctrl_c_anywhere_in_the_handoff_stops_and_saves_nothing(
    moments: list[str], runs: list[tuple[bool, dict[str, int]]]
) -> None:
    handoff = Handoff()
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
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines((BOX,))
        path.write_text(text, encoding="utf-8")
        patch.setattr(app_module, "run_native", handoff.run_native)
        patch.setattr(app_module, "find_ssh", handoff.find_ssh)
        patch.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        patch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        patch.setattr(
            HeadlessDriver, "suspend_application_mode", lambda _: handoff.suspend()
        )
        patch.setattr(
            HeadlessDriver, "resume_application_mode", lambda _: handoff.resume()
        )
        app = SSHWorkbenchApp((BOX,), config_path=path, file_text=text)
        # The first run that breaks the property, with why; one assertion.
        broken: tuple[object, ...] | None = None
        async with app.run_test() as pilot:
            for number, (moment, (create, statuses)) in enumerate(
                zip(moments, runs, strict=True), start=1
            ):
                # Only a new key has an ssh-keygen step.
                create = create or moment == "keygen"
                handoff.arm(moment, statuses)
                await choose(app, pilot, create)
                await wait_for(
                    pilot,
                    lambda number=number: (
                        handoff.handbacks == number
                        and "Machine 1:" in connection_status(app)
                    ),
                )
                message = connection_status(app)
                run = (number, moment, create, statuses, handoff.steps)
                if not handoff.pressed:
                    broken = (run, "no Ctrl+C was delivered")
                elif handoff.after_ctrl_c:
                    broken = (run, "steps after the Ctrl+C", handoff.after_ctrl_c)
                elif "works" in message:
                    broken = (run, message)
                elif path.read_text(encoding="utf-8") != text:
                    broken = (run, "the machine file changed")
                if broken is not None:
                    break
                # Create is offered again only while the new key does not exist.
                for name in ("id_ed25519_box", "id_ed25519_box.pub"):
                    (folder / name).unlink(missing_ok=True)
        assert broken is None, broken
