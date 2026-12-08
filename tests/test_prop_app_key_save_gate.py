"""K for a direct machine: its key is saved only once key-only login works.

A key saved after a failed login test made Connect offer only that key. For
any offer in the picker (each .pub in the SSH folder, or Create) and any exit
status of each handed-off step, the machine file changes only when every step
exited 0, and then names exactly the chosen key. Everything is fictional and
substituted: no real ssh, ssh-keygen, key or SSH folder.
"""

import base64
import struct
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import OptionList

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, read_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
# Seeds of the fictional public keys: one per .pub file, and one that the
# substituted ssh-keygen writes for Create.
CREATED_SEED = 9


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


def public_key(seed: int, comment: str) -> PublicKey:
    return PublicKey("ssh-ed25519", blob(seed), comment)


class Native:
    """Records each handed-off command and exits with the status drawn for its
    step; ssh-keygen writes a fictional key pair."""

    def __init__(self, statuses: dict[str, int]) -> None:
        self.statuses = statuses
        self.calls: list[list[str]] = []

    @staticmethod
    def step(arguments: list[str]) -> str:
        if arguments[0] == KEYGEN:
            return "keygen"
        return "test" if arguments[-1] == "exit" else "install"

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        step = self.step(arguments)
        if step == "keygen":
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            created = public_key(CREATED_SEED, "created").line
            Path(f"{private}.pub").write_text(created + "\n", encoding="ascii")
        return self.statuses.get(step, 0)


def substitute(monkeypatch: pytest.MonkeyPatch, folder: Path, native: Native) -> None:
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    monkeypatch.setattr(app_module, "run_native", native)
    monkeypatch.setattr(app_module, "find_ssh", lambda: SSH)
    monkeypatch.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
    monkeypatch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
    monkeypatch.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
    monkeypatch.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)


def result_text(app: SSHWorkbenchApp) -> str:
    """The key setup result without its glyph."""
    slot = app.query_one("#connection-status")
    message = getattr(slot, "message", None)
    return message if isinstance(message, str) else str(slot.content)


# push_screen makes a screen current before it has composed its widgets.
def showing(app: SSHWorkbenchApp, kind: type) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def installed_seed(native: Native) -> int:
    """Which fictional key the install step sent: its blob is in the command."""
    (install,) = [call for call in native.calls if Native.step(call) == "install"]
    command = install[-1]
    (seed,) = [seed for seed in range(256) if blob(seed) in command]
    return seed


async def choose(app: SSHWorkbenchApp, pilot, index: int) -> None:
    """K, then the picker's offer at `index`, one key at a time."""
    await pilot.press("k")
    await wait_for(pilot, lambda: showing(app, KeySetup))
    options = app.screen.query_one(OptionList)
    await wait_for(pilot, lambda: options.highlighted == 0)
    for row in range(1, index + 1):
        await pilot.press("down")
        await wait_for(pilot, lambda row=row: options.highlighted == row)
    await pilot.press("enter")
    await wait_for(pilot, lambda: "Machine 1:" in result_text(app))


STEPS = ("keygen", "install", "test")
SAVED = " The key is saved as this machine's key."
NOT_SAVED = " The key was not saved as this machine's key."


# The simplest draw is a Create whose login test fails; "none" lets every
# step exit 0.
FAILURES = st.tuples(
    st.sampled_from(["test", "install", "keygen", "none"]), st.integers(1, 255)
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(
    names=st.lists(
        st.sampled_from(["id_a", "id_b", "id_rsa", "id_work", "laptop"]),
        unique=True,
        max_size=3,
    ),
    own_key=st.booleans(),
    pick=st.integers(0, 3),
    failure=FAILURES,
)
async def test_a_direct_machines_key_is_saved_only_when_every_step_exits_0(
    names: list[str],
    own_key: bool,
    pick: int,
    failure: tuple[str, int],
) -> None:
    step, status = failure
    statuses = {} if step == "none" else {step: status}
    native = Native(statuses)
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as monkeypatch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        seeds = {}
        for seed, name in enumerate(names, start=1):
            (folder / f"{name}.pub").write_text(
                public_key(seed, name).line + "\n", "ascii"
            )
            seeds[seed] = folder / name
        seeds[CREATED_SEED] = folder / "id_ed25519_box"
        key = None
        if own_key:
            own = root / "own" / "id_own"
            own.parent.mkdir()
            Path(f"{own}.pub").write_text(public_key(40, "own").line + "\n", "ascii")
            seeds[40] = own
            key = str(own)
        box = Machine("box", "Box", user="dev", addresses=("192.0.2.60",), key=key)
        path = root / "machines.toml"
        text = format_machines((box,))
        path.write_text(text, encoding="utf-8")
        substitute(monkeypatch, folder, native)
        # The machine's own key is its only offer; else each .pub, then Create.
        offers = 1 if own_key else len(names) + 1
        index = min(pick, offers - 1)
        app = SSHWorkbenchApp((box,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            await choose(app, pilot, index)
            message = result_text(app)
        after = path.read_text(encoding="utf-8")
        saved = read_machines(path)[0]

    ran = [Native.step(call) for call in native.calls]
    creates = not own_key and index == len(names)
    planned = [step for step in STEPS if step != "keygen" or creates]
    # Each step runs only after the ones before it exited 0.
    failed = [step for step in planned if statuses.get(step, 0) != 0]
    expected = planned[: planned.index(failed[0]) + 1] if failed else planned
    assert ran == expected
    chosen = seeds[CREATED_SEED] if creates else None
    if "install" in ran:
        chosen = seeds[installed_seed(native)]
    if own_key or failed:
        # Nothing to save, or login was not shown to work: the file is untouched.
        assert after == text
        assert SAVED not in message
    else:
        # Every step exited 0: the file now names exactly the chosen key.
        assert chosen is not None
        assert saved == [replace(box, key=str(chosen))]
        assert message.endswith(f"{SAVED} Machine 1: box")
    if not own_key and failed == ["test"]:
        assert message.endswith(f"{NOT_SAVED} Machine 1: box")
    if own_key:
        assert NOT_SAVED not in message
