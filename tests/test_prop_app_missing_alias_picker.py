"""K during the startup review, for any set of aliases it finds missing.

Machines with aliases the previous run saw as literal `Host` names start the
app; the SSH config now lists only some of them, so the review finds the rest
missing. The review and K's `ssh -G` are each held, so every example fixes
which machine K is pressed on and the order of the two answers. Whatever the
order, once the review has answered, K's picker is open only for a machine
whose alias the review kept, and Enter on a missing alias installs nothing.
Everything is fictional and substituted: no real ssh, key, SSH folder or
machine file.
"""

import base64
import platform
import struct
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import aliases as aliases_module
from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.aliases import AliasMemory, AliasRecord, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey
from ssh_workbench.status import AliasTarget

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
# K's ssh -G answers before the review, so the picker is open when it answers;
# or the review answers while K's ssh -G is still held.
ORDERS = ("picker-open-at-review", "review-while-k-waits")


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


KEY = PublicKey("ssh-ed25519", blob(1), "a")


class Native:
    """Records each handed-off command; every step exits 0."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        return 0


class Held:
    """Every ssh -G waits for `gate`; port checks find nothing."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        self.gate.wait(30)
        return AliasTarget("192.0.2.99", 22, proxied=False, user="dev")

    def port_open(self, host: str, port: int) -> bool:
        return False


class HeldReview:
    """The real review, run once `gate` is set."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.review = aliases_module.review

    def __call__(self, *args, **kwargs):
        self.entered.set()
        self.gate.wait(30)
        return self.review(*args, **kwargs)


def machines_for(kept: list[bool]) -> tuple[Machine, ...]:
    return tuple(
        Machine(f"m{index}", f"Machine {index}", alias=f"h{index}-host")
        for index in range(len(kept))
    )


@contextmanager
def workspace(
    machines: tuple[Machine, ...], kept: list[bool]
) -> Iterator[tuple[Path, str, Native, Held, HeldReview]]:
    """For one example: an SSH folder listing the kept aliases and one key,
    the machine file, the previous run's state naming every alias, and the
    substituted native boundary, checker and review."""
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as mp:
        root = Path(name)
        folder = root / "ssh"
        folder.mkdir()
        listed = [m.alias for m, keep in zip(machines, kept, strict=True) if keep]
        (folder / "config").write_text(
            "".join(f"Host {alias}\n    User dev\n" for alias in listed),
            encoding="ascii",
        )
        (folder / "id_a.pub").write_text(KEY.line + "\n", "ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        every = tuple(machine.alias for machine in machines)
        previous = AliasMemory(
            every,
            {
                alias: AliasRecord(f"192.0.2.{10 + index}", "dev", 22)
                for index, alias in enumerate(every)
            },
            {},
        )
        state_path(path, platform.node()).write_text(
            format_state(previous, platform.node()), encoding="utf-8"
        )
        native, checker, held = Native(), Held(), HeldReview()
        mp.setattr(app_module, "review", held)
        mp.setattr(app_module, "run_native", native)
        mp.setattr(app_module, "find_ssh", lambda: SSH)
        mp.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        mp.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        mp.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
        mp.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
        try:
            yield path, text, native, checker, held
        finally:
            checker.gate.set()
            held.gate.set()


def picker_alias(app: SSHWorkbenchApp) -> str | None:
    screen = app.screen
    return screen.machine.alias if isinstance(screen, KeySetup) else None


@st.composite
def scenarios(draw: st.DrawFn) -> tuple[list[bool], int, str]:
    kept = draw(st.lists(st.booleans(), min_size=1, max_size=3))
    selected = draw(st.integers(0, len(kept) - 1))
    return kept, selected, draw(st.sampled_from(ORDERS))


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(scenarios())
async def test_k_during_the_review_opens_a_picker_only_for_a_kept_alias(
    scenario: tuple[list[bool], int, str],
) -> None:
    kept, selected, order = scenario
    machines = machines_for(kept)
    machine = machines[selected]
    with workspace(machines, kept) as (path, text, native, checker, held):
        app = SSHWorkbenchApp(
            machines, config_path=path, file_text=text, checker=checker
        )
        async with app.run_test() as pilot:
            await wait_for(pilot, held.entered.is_set)
            for index in range(1, selected + 1):
                await pilot.press("down")
                await wait_for(pilot, lambda: app._selected_index() == index)
            assert app._selected_index() == selected
            if order == "picker-open-at-review":
                checker.gate.set()
                await pilot.press("k")
                await wait_for(pilot, lambda: showing(app, KeySetup))
                held.gate.set()
                await wait_for(pilot, lambda: app._reviewing == frozenset())
            else:
                await pilot.press("k")
                await wait_for(pilot, lambda: checker.resolved == [machine.alias])
                held.gate.set()
                await wait_for(pilot, lambda: app._reviewing == frozenset())
                checker.gate.set()
                await wait_for(pilot, lambda: app._key_waiting is None)
            await pilot.pause()
            missing = {
                m.alias for m, keep in zip(machines, kept, strict=True) if not keep
            }
            assert set(app._missing) == missing
            # The picker is open exactly when the review kept K's alias.
            if kept[selected]:
                assert picker_alias(app) == machine.alias
                await pilot.press("escape")
                await wait_for(pilot, lambda: not isinstance(app.screen, KeySetup))
            else:
                assert picker_alias(app) is None
                assert app.check_action("key_setup", ()) is None
                # Enter, as the user would press it in the picker.
                await pilot.press("enter")
                await pilot.pause()
                assert picker_alias(app) is None
        assert path.read_text(encoding="utf-8") == text
    assert native.calls == []
