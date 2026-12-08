"""K for an alias: a passing login test says plainly that the key works only
when the alias's own SSH config names that key.

The alias's config decides which keys SSH offers. When it doesn't name the
chosen key, SSH may log in with another one, so a passing test proves only
that some key works. For any set of .pub files, any IdentityFile lines (as
`~/`, absolute or `.pub` values, naming keys that exist or not, Create's
included), IdentitiesOnly on or off, any offer and any test status, the
result says "Key login works." exactly when the config names the chosen key,
and otherwise gives the IdentityFile line. Everything is fictional and
substituted: no real ssh, ssh-keygen, key, SSH config or SSH folder.
"""

import base64
import struct
import tempfile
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


class FakeChecker:
    """ssh -G's answer for the alias, substituted; no port is open."""

    def __init__(self, target: AliasTarget) -> None:
        self.target = target
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        return self.target

    def port_open(self, host: str, port: int) -> bool:
        return False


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


GARDEN = Machine("garden", "Garden", alias="garden-host")
NEW_KEY = "id_ed25519_garden"
WORKS = "Key login works. Machine 1: garden"
MAY_HAVE = "Key-only login works, but SSH may have used another key. "
# How an IdentityFile line can name a key: from the home folder, absolutely,
# or by its .pub (which SSH uses only through an agent).
FORMS = ("tilde", "absolute", "pub")


def identity_value(folder: Path, name: str, form: str) -> str:
    if form == "tilde":
        return f"~/{folder.name}/{name}"
    if form == "absolute":
        return str(folder / name)
    return f"~/{folder.name}/{name}.pub"


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    names=st.lists(
        st.sampled_from(["id_a", "id_b", "id_lab", "work"]), unique=True, max_size=3
    ),
    lines=st.lists(
        st.tuples(
            st.sampled_from(["id_a", "id_b", "id_lab", "work", NEW_KEY, "id_gone"]),
            st.sampled_from(FORMS),
        ),
        max_size=4,
    ),
    identities_only=st.booleans(),
    pick=st.integers(0, 3),
    test_status=st.integers(0, 255),
)
async def test_a_passing_alias_test_says_it_works_only_for_a_key_the_config_names(
    names: list[str],
    lines: list[tuple[str, str]],
    identities_only: bool,
    pick: int,
    test_status: int,
) -> None:
    native = Native({"test": test_status})
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as monkeypatch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        seeds = {CREATED_SEED: NEW_KEY}
        for seed, name in enumerate(names, start=1):
            (folder / f"{name}.pub").write_text(
                public_key(seed, name).line + "\n", "ascii"
            )
            seeds[seed] = name
        target = AliasTarget(
            "192.0.2.10",
            22,
            proxied=False,
            user="dev",
            identity_files=tuple(
                identity_value(folder, name, form) for name, form in lines
            ),
            identities_only=identities_only,
        )
        checker = FakeChecker(target)
        path = root / "machines.toml"
        text = format_machines((GARDEN,))
        path.write_text(text, encoding="utf-8")
        substitute(monkeypatch, folder, native)
        # Each .pub is offered once, the config's own first, then Create.
        index = min(pick, len(names))
        app = SSHWorkbenchApp(
            (GARDEN,), config_path=path, file_text=text, checker=checker
        )
        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: checker.resolved == ["garden-host"])
            await choose(app, pilot, index)
            message = result_text(app)
        after = path.read_text(encoding="utf-8")

    assert [Native.step(call) for call in native.calls][-2:] == ["install", "test"]
    chosen = seeds[installed_seed(native)]
    line = f"IdentityFile {folder / chosen}"
    named = {name for name, form in lines}
    by_key = {name for name, form in lines if form != "pub"}
    if test_status == 0:
        if chosen in named:
            assert message == WORKS
        else:
            # SSH may have offered a key the config names and logged in with it.
            assert message.startswith(MAY_HAVE)
            assert message.endswith(f"{line} Machine 1: garden")
            assert "Key login works." not in message
    else:
        # A failed test explains the line only for a key SSH could not use
        # directly: one the config doesn't name, or names only by its .pub.
        assert message.startswith("The key was installed, but key-only login failed")
        assert (line in message) == (chosen not in by_key)
    # An alias's key is never saved in the machine file.
    assert after == text
