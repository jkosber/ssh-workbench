"""Property: only the latest K lookup's answer opens the key picker.

K on an alias machine runs ssh -G in a thread and opens the picker with its
answer. A move away and back, or a screen opened and closed, drops the wait,
and K then looks up again. Before 66f3704 an answer counted when it named the
machine being waited for, so an earlier lookup's answer that arrived first
opened the picker with that earlier, stale answer.
"""

import base64
import struct
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets import ListView, OptionList

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import ConfirmDelete, KeySetup
from ssh_workbench.status import AliasTarget

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", alias="garden-host")
BOX = Machine("box", "Box", user="example", addresses=("192.0.2.60",))
# Calls of ssh -G a test may make: startup's and up to three K lookups.
MOST_CALLS = 4


def public_key_line(seed: int, comment: str) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return f"ssh-ed25519 {base64.b64encode(data).decode()} {comment}"


class HeldPerCall:
    """Each ssh -G call waits for its own event and offers its own key."""

    def __init__(self) -> None:
        self.holds = [threading.Event() for _ in range(MOST_CALLS)]
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget:
        call = len(self.resolved)
        self.resolved.append(alias)
        self.holds[call].wait(30)
        return AliasTarget(
            "192.0.2.10",
            22,
            proxied=False,
            identity_files=(f"~/ssh/id_{call}",),
            identities_only=True,
        )

    def port_open(self, host: str, port: int) -> bool:
        return False


def showing(app: SSHWorkbenchApp, kind: type) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def first_option(app: SSHWorkbenchApp) -> str:
    """The picker's first line; it may start with a selection marker."""
    options = app.screen.query_one(OptionList)
    return str(options.get_option_at_index(0).prompt)


async def press(app: SSHWorkbenchApp, pilot, key: str, until) -> None:
    """One key, then wait until it has done what it should."""
    app.simulate_key(key)
    await wait_for(pilot, until)


async def drop_the_wait(app: SSHWorkbenchApp, pilot, how: str) -> None:
    if how == "move":
        machine_list = app.query_one("#machine-list", ListView)
        await press(app, pilot, "down", lambda: machine_list.index == 1)
        await press(app, pilot, "up", lambda: machine_list.index == 0)
    else:
        await press(app, pilot, "x", lambda: showing(app, ConfirmDelete))
        await press(app, pilot, "escape", lambda: len(app.screen_stack) == 1)


@st.composite
def lookups(draw: st.DrawFn) -> tuple[list[str], list[int]]:
    """How each wait after the first is dropped, and the order the answers
    come back in."""
    drops = draw(
        st.lists(st.sampled_from(("move", "question")), min_size=1, max_size=2)
    )
    order = draw(st.permutations(range(len(drops) + 1)))
    return drops, order


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(plan=lookups())
async def test_only_the_latest_k_lookup_opens_the_picker(
    plan: tuple[list[str], list[int]],
) -> None:
    """K, then any mix of dropped waits each followed by K again; the answers
    come back in any order. No answer but the latest lookup's opens the
    picker, and the picker offers that answer's key."""
    drops, order = plan
    latest = len(drops)
    checker = HeldPerCall()
    # The K lookups' threads, in the order K started them.
    k_threads: list[threading.Thread] = []

    def thread(*args, **kwargs) -> threading.Thread:
        started = threading.Thread(*args, **kwargs)
        if kwargs["target"].__name__ == "_resolve_key_target":
            k_threads.append(started)
        return started

    # Each example patches and makes its own folder; fixtures are shared.
    with (
        pytest.MonkeyPatch.context() as patch,
        tempfile.TemporaryDirectory() as folder,
    ):
        ssh = Path(folder) / "ssh"
        ssh.mkdir()
        (ssh / "config").write_text("", encoding="ascii")
        for call in range(MOST_CALLS):
            line = public_key_line(call + 1, f"key-{call}")
            (ssh / f"id_{call}.pub").write_text(line + "\n", encoding="ascii")
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(ssh))
        patch.setattr(app_module, "Thread", thread)
        path = Path(folder) / "machines.toml"
        text = format_machines((GARDEN, BOX))
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(
            (GARDEN, BOX), config_path=path, file_text=text, checker=checker
        )
        try:
            async with app.run_test() as pilot:
                # Startup's ssh -G answers at once.
                await wait_for(pilot, lambda: len(checker.resolved) == 1)
                checker.holds[0].set()
                for lookup in range(latest + 1):
                    if lookup:
                        await drop_the_wait(app, pilot, drops[lookup - 1])
                    calls = lookup + 2
                    await press(app, pilot, "k", lambda: len(checker.resolved) == calls)
                assert len(k_threads) == latest + 1
                opened = False
                for lookup in order:
                    checker.holds[lookup + 1].set()
                    k_threads[lookup].join(5)
                    await pilot.pause()
                    if lookup == latest:
                        await wait_for(pilot, lambda: showing(app, KeySetup))
                        opened = True
                    # An earlier answer never opens the picker, nor a second one.
                    assert isinstance(app.screen, KeySetup) is opened
                    assert len(app.screen_stack) == (2 if opened else 1)
                    if opened:
                        offered = f"id_{latest + 1}.pub (your SSH config offers this)"
                        assert first_option(app).endswith(offered)
        finally:
            for hold in checker.holds:
                hold.set()
