"""K's ssh -G answer opens the key picker only where the user still waits for it.

Property over event orders: K on a machine with an alias, then any sequence of
K, Down, Up, C and E-then-Escape while every ssh -G is held. When the answers
come, the picker opens exactly when nothing since the last lookup moved the
selection, opened a screen or handed off the terminal, and only for that
machine; a K on the machine K already waits for says so and starts no lookup.
"""

import base64
import struct
import tempfile
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import ListView

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup, MachineForm
from ssh_workbench.keys import PublicKey

pytestmark = [pytest.mark.usefixtures("no_external_actions", "no_app_connections")]

MACHINES = (
    Machine("garden", "Garden", alias="garden-host"),
    Machine("shed", "Shed", alias="shed-host"),
    Machine("orchard", "Orchard", alias="orchard-host"),
)
STEPS = st.lists(st.sampled_from(["k", "down", "up", "c", "e"]), min_size=1, max_size=5)


class Probe(SSHWorkbenchApp):
    """Counts the K and C actions it has run, so a test can wait for each."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.k_done = 0
        self.c_done = 0

    def action_key_setup(self) -> None:
        super().action_key_setup()
        self.k_done += 1

    def action_connect(self) -> None:
        super().action_connect()
        self.c_done += 1


class HeldChecker:
    """Every ssh -G waits for `hold`; no port is open."""

    def __init__(self, hold: threading.Event) -> None:
        self.hold = hold
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> None:
        self.resolved.append(alias)
        self.hold.wait(30)

    def port_open(self, host: str, port: int) -> bool:
        return False


def public_key_line() -> str:
    data = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + b"\1" * 32
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), "a").line


def result_text(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(steps=STEPS)
async def test_k_answer_opens_the_picker_only_while_k_still_waits(
    steps: list[str],
) -> None:
    hold = threading.Event()
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        (folder / "id_a.pub").write_text(public_key_line() + "\n", encoding="ascii")
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines(MACHINES)
        path.write_text(text, encoding="utf-8")
        patch.setattr(app_module, "run_native", Mock(return_value=0))
        patch.setattr(app_module, "find_ssh", lambda: "/fictional/ssh")
        patch.setattr(keys, "find_ssh_keygen", lambda: "/fictional/ssh-keygen")
        patch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        patch.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
        patch.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
        launch = Mock(return_value=0)
        patch.setattr(app_module, "launch_ssh", launch)
        threads: list[threading.Thread] = []
        lookups: list[str] = []

        def thread(*args, **kwargs) -> threading.Thread:
            target = kwargs.get("target")
            if getattr(target, "__name__", "") == "_resolve_key_target":
                lookups.append(kwargs["args"][-1].id)
            threads.append(threading.Thread(*args, **kwargs))
            return threads[-1]

        patch.setattr(app_module, "Thread", thread)
        checker = HeldChecker(hold)
        app = Probe(MACHINES, config_path=path, file_text=text, checker=checker)
        try:
            async with app.run_test(size=(60, 16)) as pilot:
                listing = app.query_one(ListView)
                await wait_for(pilot, lambda: len(checker.resolved) == len(MACHINES))
                selected = 0
                waiting: int | None = None
                expected_lookups: list[str] = []
                presses = {"k": 0, "c": 0}
                for step in ["k", *steps]:
                    if step == "k":
                        presses["k"] += 1
                        await pilot.press("k")
                        await wait_for(pilot, lambda: app.k_done == presses["k"])
                        machine = MACHINES[selected]
                        if waiting == selected:
                            assert result_text(app) == (
                                f"Still looking up {machine.alias} in your SSH "
                                f"config. Machine {selected + 1}: {machine.id}"
                            )
                        else:
                            waiting = selected
                            expected_lookups.append(machine.id)
                        assert lookups == expected_lookups
                    elif step in ("down", "up"):
                        moved = selected + (1 if step == "down" else -1)
                        moved = min(max(moved, 0), len(MACHINES) - 1)
                        await pilot.press(step)
                        await wait_for(pilot, lambda: listing.index == moved)
                        if moved != selected:
                            waiting = None
                        selected = moved
                    elif step == "c":
                        presses["c"] += 1
                        await pilot.press("c")
                        await wait_for(pilot, lambda: app.c_done == presses["c"])
                        assert launch.call_count == presses["c"]
                        waiting = None
                    else:
                        await pilot.press("e")
                        await wait_for(pilot, lambda: showing(app, MachineForm))
                        await pilot.press("escape")
                        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
                        waiting = None
                hold.set()
                await wait_for(pilot, lambda: not any(t.is_alive() for t in threads))
                # Each answer was queued before its thread ended; a callback
                # queued after them runs once they are handled.
                await pilot.pause()
                handled: list[bool] = []
                app.call_later(handled.append, True)
                await wait_for(pilot, lambda: handled)
                if waiting is None:
                    assert not isinstance(app.screen, KeySetup)
                    assert len(app.screen_stack) == 1
                else:
                    await wait_for(pilot, lambda: showing(app, KeySetup))
                    assert app.screen.machine == MACHINES[waiting]
                    assert len(app.screen_stack) == 2
        finally:
            hold.set()
