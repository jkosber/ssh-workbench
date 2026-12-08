"""K offers only usable keys, and names the configured keys it leaves out.

Properties for the fix that stopped K from opening an empty key picker, from
opening the picker for a machine key without a valid .pub, and from leaving an
alias's configured keys without a valid .pub unnamed. Each example builds its
own fictional SSH folder in a fresh temporary folder.
"""

import base64
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import OptionList

from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.status import AliasTarget

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

NAMES = ("id_a", "id_b", "my key")
NO_KEY = (
    "No key to offer: your SSH folder has no valid .pub file, and a key named "
    "{} already exists; nothing was installed."
)
PRINTABLE = st.characters(min_codepoint=32, max_codepoint=126)


def blob(seed: int, key_type: bytes = b"ssh-ed25519") -> str:
    data = struct.pack(">I", len(key_type)) + key_type + struct.pack(">I", 32)
    return base64.b64encode(data + bytes([seed]) * 32).decode()


@st.composite
def valid_pub(draw) -> str:
    """One OpenSSH public key line, with or without a comment and line ending."""
    line = f"ssh-ed25519 {blob(draw(st.integers(0, 255)))}"
    comment = draw(st.text(PRINTABLE, max_size=12))
    if comment:
        line += f" {comment}"
    return line + draw(st.sampled_from(["", "\n", "\r\n"]))


@st.composite
def invalid_pub(draw) -> str:
    """Text that is not one valid OpenSSH public key, by construction."""
    good = f"ssh-ed25519 {blob(draw(st.integers(0, 255)))}"
    return draw(
        st.one_of(
            st.just(""),
            # No key type starts with "x".
            st.text(PRINTABLE, max_size=20).map(lambda text: "x" + text),
            # The blob names another type than the line.
            st.just(f"ssh-rsa {good.split()[1]}\n"),
            # Two keys are not one.
            st.just(f"{good}\n{good}\n"),
            # Not ASCII.
            st.just(f"{good} caf\u00e9\n"),
        )
    )


# A .pub file: None when it does not exist.
PUB = st.one_of(st.none(), invalid_pub(), valid_pub())


@dataclass
class Folder:
    privates: dict[str, bool]
    pubs: dict[str, str | None]

    def write(self, folder: Path) -> None:
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        for name, exists in self.privates.items():
            if exists:
                (folder / name).write_text("fictional private half\n", "ascii")
        for name, text in self.pubs.items():
            if text is not None:
                (folder / f"{name}.pub").write_bytes(text.encode("utf-8"))

    def valid(self, name: str) -> bool:
        text = self.pubs.get(name)
        return (
            text is not None
            and text.startswith("ssh-ed25519 ")
            and (text.rstrip("\r\n").count("\n") == 0 and text.isascii())
        )


@st.composite
def folders(draw, new_key: str) -> Folder:
    """Draws the SSH folder; the simplest draw has the new key's name taken and
    no .pub at all, so nothing can be offered."""
    names = (*NAMES, new_key)
    privates = {name: not draw(st.booleans()) for name in names}
    pubs = {name: draw(PUB) for name in names}
    return Folder(privates, pubs)


def unlisted_text(names: list[str]) -> str | None:
    if not names:
        return None
    if len(names) == 1:
        return (
            f"Not listed: {names[0]}, which your SSH config offers, has no valid "
            ".pub file."
        )
    listed = f"{', '.join(names[:-1])} and {names[-1]}"
    return (
        f"Not listed: {listed}, which your SSH config offers, have no valid .pub file."
    )


def configured(values: list[str]) -> list[str]:
    """Key names in the order the config first names them, as a key or its .pub."""
    names: list[str] = []
    for value in values:
        name = value.removeprefix("~/ssh/").removesuffix(".pub")
        if name not in names:
            names.append(name)
    return names


def expected_labels(state: Folder, values: list[str] | None, new_key: str) -> list[str]:
    named = configured(values or [])
    labels = [
        f"{name}.pub (your SSH config offers this)"
        for name in named
        if state.valid(name)
    ]
    labels += [
        f"{name}.pub"
        for name in sorted(state.pubs)
        if state.valid(name) and name not in named
    ]
    if not state.privates[new_key] and state.pubs[new_key] is None:
        labels.append(f"Create a new key: {new_key}")
    return labels


def expected_unlisted(state: Folder, values: list[str] | None) -> list[str]:
    return [
        name
        for name in configured(values or [])
        if state.privates.get(name, False) and not state.valid(name)
    ]


class FakeChecker:
    def __init__(self, target: AliasTarget | None) -> None:
        self.target = target
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        return self.target

    def port_open(self, host: str, port: int) -> bool:
        return False


def option_labels(screen: KeySetup) -> list[str]:
    options = screen.query_one(OptionList)
    return [
        str(options.get_option_at_index(index).prompt)[1:]
        for index in range(options.option_count)
    ]


def status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


def unlisted_lines(screen: KeySetup) -> list[str]:
    return [str(widget.content) for widget in screen.query("#key-unlisted")]


ALIAS = "garden-host"
GARDEN = Machine("garden", "Garden", alias=ALIAS)
BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))

# A config value names a key by its path under "~/ssh" or by its .pub; it may
# name a key twice, or name the key Create would make.
CONFIG_VALUES = st.lists(
    st.sampled_from([*NAMES, "id_ed25519_garden", "id_gone"]).flatmap(
        lambda name: st.sampled_from([f"~/ssh/{name}", f"~/ssh/{name}.pub"])
    ),
    max_size=5,
)


class Outcome:
    """What one K did: the picker's labels and not-listed lines, or None and
    the status line."""

    def __init__(self, app: SSHWorkbenchApp) -> None:
        screen = app.screen
        if isinstance(screen, KeySetup):
            self.labels: list[str] | None = option_labels(screen)
            self.lines = unlisted_lines(screen)
            self.status: str | None = None
        else:
            self.labels = None
            self.lines = []
            self.status = status(app)


async def k_once(app: SSHWorkbenchApp, pilot, close: bool = True) -> Outcome:
    """Run K's action for the selected machine, read what it did, and close the
    picker if it opened and `close` asks for that."""
    await app.run_action("key_setup")
    # A direct machine's K decides at once; an alias's after its lookup, before
    # which the status line is empty. A picker counts once it is mounted.
    await wait_for(
        pilot,
        lambda: (
            showing(app, KeySetup)
            if isinstance(app.screen, KeySetup)
            else "Machine 1:" in status(app)
        ),
    )
    outcome = Outcome(app)
    if close and isinstance(app.screen, KeySetup):
        await app.run_action("cancel", app.screen)
        await wait_for(pilot, lambda: not isinstance(app.screen, KeySetup))
    return outcome


def machine_file(root: Path, machine: Machine) -> tuple[Path, str]:
    path = root / "machines.toml"
    text = format_machines((machine,))
    path.write_text(text, encoding="utf-8")
    return path, text


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(states=st.lists(folders("id_ed25519_box"), min_size=1, max_size=2))
async def test_k_opens_the_picker_only_with_a_choice_and_lists_each_one(
    states: list[Folder],
) -> None:
    """For any SSH folder, K for a direct machine without a key opens the picker
    exactly when there is a key to offer, listing the folder's valid .pub files
    by name and then Create when its name is free; with nothing to offer it
    opens no picker and says so. One app meets each folder in turn."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        path, text = machine_file(root, BOX)
        app = SSHWorkbenchApp((BOX,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            for number, state in enumerate(states):
                folder = root / f"ssh{number}"
                state.write(folder)
                mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
                outcome = await k_once(app, pilot)
                expected = expected_labels(state, None, "id_ed25519_box")
                if expected:
                    assert outcome.labels == expected
                else:
                    assert outcome.labels is None, (
                        f"an empty picker opened: {outcome.labels}"
                    )
                    assert outcome.status == (
                        f"{NO_KEY.format('id_ed25519_box')} Machine 1: box"
                    )


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    state=folders("id_ed25519_garden"),
    values=CONFIG_VALUES.filter(bool),
)
async def test_k_names_each_configured_key_without_a_valid_pub(
    state: Folder, values: list[str]
) -> None:
    """For any keys an alias's config names, K lists the usable ones first, and
    names each one whose private file exists without a valid .pub once, in the
    config's order, under the picker's list or after the no-key message; no
    other key is named."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        folder = root / "ssh"
        state.write(folder)
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path, text = machine_file(root, GARDEN)
        target = AliasTarget(
            "192.0.2.10", 22, proxied=False, identity_files=tuple(values)
        )
        checker = FakeChecker(target)
        app = SSHWorkbenchApp(
            (GARDEN,), config_path=path, file_text=text, checker=checker
        )
        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: checker.resolved == [ALIAS])
            outcome = await k_once(app, pilot, close=False)
    labels = expected_labels(state, values, "id_ed25519_garden")
    text = unlisted_text(expected_unlisted(state, values))
    if outcome.labels is not None:
        assert outcome.lines == ([] if text is None else [text])
        assert labels, f"a picker opened with nothing to offer: {outcome.labels}"
        assert outcome.labels == labels
    else:
        message = NO_KEY.format("id_ed25519_garden")
        if text is not None:
            message += f" {text}"
        assert outcome.status == f"{message} Machine 1: garden"
        assert not labels


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(pubs=st.lists(PUB, min_size=1, max_size=2))
async def test_a_machines_own_key_opens_the_picker_only_with_a_valid_pub(
    pubs: list[str | None],
) -> None:
    """For any .pub beside a direct machine's own key, K offers that key alone
    when the .pub holds one valid key; otherwise it opens no picker and names
    the .pub's problem. One app meets each .pub in turn."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        folder = root / "ssh"
        folder.mkdir()
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        key = root / "keys" / "id_keyed"
        key.parent.mkdir()
        key.write_text("fictional private half\n", "ascii")
        public = Path(f"{key}.pub")
        machine = Machine("keyed", "Keyed", addresses=("192.0.2.61",), key=str(key))
        path, text = machine_file(root, machine)
        app = SSHWorkbenchApp((machine,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            for pub in pubs:
                public.unlink(missing_ok=True)
                if pub is not None:
                    public.write_bytes(pub.encode("utf-8"))
                outcome = await k_once(app, pilot)
                if pub is not None and Folder({}, {"k": pub}).valid("k"):
                    assert outcome.labels == [f"{key} (this machine's key)"]
                    continue
                assert outcome.labels is None, f"a picker opened: {outcome.labels}"
                problem = (
                    "Could not read id_keyed.pub"
                    if pub is None
                    else "id_keyed.pub is not a single valid OpenSSH public key"
                )
                assert outcome.status == (
                    f"{problem}; nothing was installed. Machine 1: keyed"
                )
