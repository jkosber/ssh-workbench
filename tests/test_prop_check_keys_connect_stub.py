"""C in scripts/check_keys.py never reaches native SSH, for any machine file and
any order of moves and C presses.

The fixture promises never to run SSH: K's steps are its local children, and C
must not reach ssh.py's own lookup or launch. ssh.find_ssh and ssh.run_native
are replaced by recorders, the terminal handoff by an event list, and the
app's run by a headless pilot. Each example writes its own machine file in its
own temporary folder before main() runs, and presses one key at a time.
"""

import asyncio
import importlib.util
import socket
import sys
import tempfile
from pathlib import Path
from types import ModuleType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import ListView

from ssh_workbench import ssh
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines

ROOT = Path(__file__).resolve().parents[1]
CHECK_KEYS = ROOT / "scripts" / "check_keys.py"
STUB = "C does not start SSH in this key-setup check."

IDS = st.from_regex(r"[a-z][a-z0-9]{0,7}", fullmatch=True)


@st.composite
def machines(draw: st.DrawFn) -> tuple[Machine, ...]:
    """One to four machines with distinct ids, each direct or behind an alias."""
    ids = draw(st.lists(IDS, min_size=1, max_size=4, unique=True))
    drawn = []
    for number, machine_id in enumerate(ids):
        name = f"Machine {machine_id}"
        if draw(st.booleans()):
            drawn.append(Machine(machine_id, name, alias=f"{machine_id}-host"))
        else:
            port = draw(st.sampled_from([22, 2222]))
            address = f"192.0.2.{number + 70}"
            drawn.append(
                Machine(machine_id, name, user="dev", addresses=(address,), port=port)
            )
    return tuple(drawn)


KEYS = st.lists(st.sampled_from(["down", "up", "c", "C"]), max_size=3).map(
    lambda keys: [*keys, "c"]
)


def load_check_keys() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_keys_prop_under_test", CHECK_KEYS
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def connection_status(app: SSHWorkbenchApp) -> str:
    slot = app.query_one("#connection-status")
    message = getattr(slot, "message", None)
    return message if isinstance(message, str) else str(slot.content)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(listed=machines(), keys=KEYS)
def test_c_in_the_key_check_never_reaches_native_ssh(
    listed: tuple[Machine, ...], keys: list[str]
) -> None:
    check_keys = load_check_keys()
    native: list[tuple[str, object]] = []
    events: list[str] = []
    results: list[tuple[int, str]] = []
    expected: list[tuple[int, str]] = []

    def find_ssh() -> str:
        native.append(("find_ssh", None))
        return "ssh-recorder"

    def run_native(arguments: list[str], name: str = "SSH") -> int:
        native.append(("run_native", list(arguments)))
        return 0

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("The key fixture attempted a socket connection")

    async def drive(app: SSHWorkbenchApp) -> None:
        # The Windows loop's local socket pair exists before these guards.
        with pytest.MonkeyPatch.context() as guard:
            guard.setattr(socket.socket, "connect", unexpected)
            guard.setattr(socket.socket, "connect_ex", unexpected)
            async with app.run_test(size=(80, 24)) as pilot:
                # R is offered again once the startup review has reported.
                await wait_for(pilot, lambda: app.check_action("refresh", ()) is True)
                machine_list = app.query_one(ListView)
                await wait_for(pilot, lambda: machine_list.index == 0)
                index = 0
                for key in keys:
                    handoffs = len(events)
                    await pilot.press(key)
                    if key in ("down", "up"):
                        step = 1 if key == "down" else -1
                        index = min(max(index + step, 0), len(listed) - 1)
                        await wait_for(pilot, lambda: machine_list.index == index)
                        continue
                    await wait_for(pilot, lambda: len(events) == handoffs + 2)
                    results.append((index, connection_status(app)))
                    expected.append(
                        (index, f"{STUB} Machine {index + 1}: {listed[index].id}")
                    )
                await pilot.press("q")
                await wait_for(pilot, lambda: not app.is_running)

    with (
        tempfile.TemporaryDirectory(prefix="prop-check-keys-") as directory,
        pytest.MonkeyPatch.context() as patches,
    ):
        folder = Path(directory) / "keys"
        folder.mkdir()
        # prepare() keeps a machine file that is already there.
        (folder / "machines.toml").write_text(format_machines(listed), "utf-8")
        # main() sets this itself; the context puts the test's value back.
        patches.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "ssh"))
        # ssh.launch_ssh looks these up in its own module, not in app's.
        patches.setattr(ssh, "find_ssh", find_ssh)
        patches.setattr(ssh, "run_native", run_native)
        patches.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        patches.setattr(
            HeadlessDriver,
            "suspend_application_mode",
            lambda self: events.append("suspend"),
        )
        patches.setattr(
            HeadlessDriver,
            "resume_application_mode",
            lambda self: events.append("resume"),
        )
        patches.setattr(SSHWorkbenchApp, "run", lambda app: asyncio.run(drive(app)))
        patches.setattr(sys, "argv", [str(CHECK_KEYS), "--folder", str(folder)])

        status = check_keys.main()

    assert native == []
    assert results == expected
    assert events == ["suspend", "resume"] * len(expected)
    assert status == 0
