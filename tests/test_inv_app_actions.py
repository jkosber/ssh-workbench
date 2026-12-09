"""Implicit invariants of the action flows in app.py: which actions run in
which state, what key setup's terminal handoff runs and saves, which keys K
offers, what A, E, U and X write, and how O's browser requests are kept to
one at a time, off the UI thread.

Most properties run the app's own methods (check_action, the actions, the key
setup steps, _hand_off, _save and the link request code) on a stand-in that
replaces only the widget queries, the modal screens and the native boundaries,
and enumerate every state of a stated finite domain. The key choices are
drawn by Hypothesis over fictional SSH folders, and the delete property drives
the real app through Textual's headless pilot. scripts/proofs/app_actions.py
runs the larger enumerations.
"""

import os
import signal
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import cache
from itertools import product
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.app import SuspendNotSupported
from textual.widgets import HelpPanel

from ssh_workbench import app as app_module
from ssh_workbench.app import Glyph, KeyTargetResolved, SSHWorkbenchApp
from ssh_workbench.config import (
    Link,
    Machine,
    format_machines,
    parse_machines,
    read_machines,
)
from ssh_workbench.forms import ConfirmDelete, KeyChoice, KeyPlan
from ssh_workbench.keys import KeySetupError, PublicKey, parse_public_key
from ssh_workbench.ssh import SSHLaunchError
from ssh_workbench.status import AliasTarget

# --- Exhaustive exploration of choice trees ---------------------------------


def explore(run: Callable[[Callable[[Sequence], object]], None]) -> int:
    """Call run(choose) once for every path through its choices; return how many.

    choose(options) returns one option; each call is a branch point, so
    choices that depend on earlier ones (a step that only runs after another)
    are enumerated only where the code reaches them.
    """
    paths = 0
    pending: list[list[int]] = [[]]
    while pending:
        prefix = pending.pop()
        trail: list[tuple[int, int]] = []

        def choose(options: Sequence, prefix: list[int] = prefix, trail=trail):
            position = len(trail)
            pick = prefix[position] if position < len(prefix) else 0
            trail.append((pick, len(options)))
            return options[pick]

        run(choose)
        paths += 1
        for position in range(len(prefix), len(trail)):
            taken = [pick for pick, _ in trail[:position]]
            pending.extend([*taken, other] for other in range(1, trail[position][1]))
    return paths


# --- Availability: check_action and the actions -----------------------------

LINKS = (
    Link("Repository", "https://example.com/garden.git"),
    Link("Documentation", "https://example.com/garden/docs"),
)
OTHER = Machine("studio-box", "Studio box", addresses=("192.0.2.40",))
GUARDED = (
    "connect",
    "open_link",
    "add",
    "edit",
    "delete",
    "key_setup",
    "update_alias",
    "refresh",
    "toggle_key_panel",
    "close_key_panel",
)
# Calls that start something: a screen, a save, a handoff, a thread, a round,
# a link request, a key setup or a panel change. Showing a result is not one.
ACTING = {
    "push_screen",
    "form",
    "save",
    "hand_off",
    "open_machine_link",
    "open_key_setup",
    "start_thread",
    "start_round",
    "mount",
    "remove",
}


def machine_shapes() -> Iterator[tuple[Machine, dict[str, str | None]]]:
    """Every machine shape check_action tells apart, with its missing aliases."""
    for count in range(len(LINKS) + 1):
        links = LINKS[:count]
        alias = Machine("garden-demo", "Garden demo", alias="garden-host", links=links)
        yield alias, {}
        yield alias, {"garden-host": None}
        yield alias, {"garden-host": "garden-new"}
        direct = Machine("box", "Box", addresses=("192.0.2.60",), links=links)
        yield replace(direct, key="~/.ssh/id_box"), {}
        yield direct, {}


@dataclass(frozen=True)
class Browser:
    machines: tuple[Machine, ...]
    index: int | None
    missing: dict[str, str | None]
    connecting: bool
    rebuilding: bool
    screens: int
    config: bool
    checker: bool
    resolves: int
    panel: bool
    link_pending: bool
    links_closed: bool


def browser_states() -> Iterator[Browser]:
    """The complete domain of what check_action and the actions read."""
    layouts: list[tuple[tuple[Machine, ...], int | None, dict]] = [((), None, {})]
    for machine, missing in machine_shapes():
        for index in (None, 0):
            layouts.append(((machine, OTHER), index, missing))
    for (machines, index, missing), flags in product(
        layouts, product((False, True), repeat=9)
    ):
        connecting, rebuilding, modal, config, checker, busy, panel, pending, closed = (
            flags
        )
        yield Browser(
            machines,
            index,
            missing,
            connecting,
            rebuilding,
            2 if modal else 1,
            config,
            checker,
            int(busy),
            panel,
            pending,
            closed,
        )


class Panels(list):
    def __init__(self, stage: Stage, open_: bool) -> None:
        super().__init__([object()] if open_ else [])
        self.stage = stage

    def remove(self) -> None:
        self.stage.effects.append("remove")


class Stage:
    """SSHWorkbenchApp's availability and action code on a stand-in for its
    widgets: the machine list is its index, the key panel a flag."""

    check_action = SSHWorkbenchApp.check_action
    _browsing = SSHWorkbenchApp._browsing
    _selected_index = SSHWorkbenchApp._selected_index
    _rename_offer = SSHWorkbenchApp._rename_offer
    _rewrite_warning = SSHWorkbenchApp._rewrite_warning
    action_connect = SSHWorkbenchApp.action_connect
    action_open_link = SSHWorkbenchApp.action_open_link
    action_add = SSHWorkbenchApp.action_add
    action_edit = SSHWorkbenchApp.action_edit
    action_delete = SSHWorkbenchApp.action_delete
    action_key_setup = SSHWorkbenchApp.action_key_setup
    action_update_alias = SSHWorkbenchApp.action_update_alias
    action_refresh = SSHWorkbenchApp.action_refresh
    action_toggle_key_panel = SSHWorkbenchApp.action_toggle_key_panel
    action_close_key_panel = SSHWorkbenchApp.action_close_key_panel

    def __init__(self, state: Browser) -> None:
        self.state = state
        self.machines = state.machines
        self._missing = dict(state.missing)
        self._connecting = state.connecting
        self._rebuilding = state.rebuilding
        self.screen_stack = [object()] * state.screens
        self.config_path = Path("machines.toml") if state.config else None
        self.checker = object() if state.checker else None
        self._resolves_running = state.resolves
        self._link_request = object() if state.link_pending else None
        self._links_closed = Event()
        if state.links_closed:
            self._links_closed.set()
        self.file_text = None
        self._update_armed = None
        self._key_waiting = None
        self._key_lookup = 0
        self.effects: list[str] = []

    def _machine_list(self):
        return SimpleNamespace(index=self.state.index) if self.machines else None

    def _resolve_key_target(self, lookup: int, machine: Machine) -> None:
        self.effects.append("resolve_key_target")

    def query(self, kind):
        assert kind is HelpPanel
        return Panels(self, self.state.panel)

    def query_one(self, selector):
        return SimpleNamespace(mount=lambda widget: self.effects.append("mount"))

    def push_screen(self, *arguments) -> None:
        self.effects.append("push_screen")

    def _form(self, *arguments):
        self.effects.append("form")

    def _save(self, *arguments, **keywords):
        self.effects.append("save")
        return None

    def _hand_off(self, steps, unsupported):
        self.effects.append("hand_off")
        return unsupported

    def _open_machine_link(self, request) -> None:
        self.effects.append("open_machine_link")

    def _open_key_setup(self, machine, target) -> None:
        self.effects.append("open_key_setup")

    def _start_thread(self, target, arguments) -> bool:
        self.effects.append("start_thread")
        return True

    def _start_round(self, resolve: bool) -> None:
        self.effects.append("start_round")

    def _show_result(self, *arguments) -> None:
        self.effects.append("show_result")

    def _show_link_result(self, *arguments) -> None:
        self.effects.append("show_link_result")

    def _show_key_result(self, *arguments) -> None:
        self.effects.append("show_key_result")


@contextmanager
def stand_in_screens() -> Iterator[None]:
    """The modal screens and the key panel as plain values: building one needs
    a running app, and Stage records the push instead."""
    with ExitStack() as stack:
        for name in ("ConfirmDelete", "LinkPicker", "KeyHelp"):
            stack.enter_context(patch.object(app_module, name, lambda *a, **k: name))
        yield


def availability_violations(state: Browser) -> list[str]:
    """Every rule the availability table breaks in one state."""
    stage = Stage(state)
    available = {name: stage.check_action(name, ()) is True for name in GUARDED}
    problems: list[str] = []
    browsing = state.screens == 1 and not state.connecting and not state.rebuilding
    selected = state.index is not None and browsing
    machine = state.machines[state.index] if state.index is not None else None
    missing = machine is not None and machine.alias in state.missing
    if not browsing and any(available.values()):
        problems.append("an action is available while not browsing")
    if not state.config and any(
        available[name] for name in ("add", "edit", "delete", "update_alias")
    ):
        problems.append("a saving action is available without a machine file")
    if (
        not state.config
        and available["key_setup"]
        and machine.alias is None
        and machine.key is None
    ):
        problems.append("K, which would save a new key, is available without a file")
    if available["connect"] and available["update_alias"]:
        problems.append("C and U are available together")
    if missing and (available["connect"] or available["key_setup"]):
        problems.append("C or K is available for a missing alias")
    if not selected and any(
        available[name]
        for name in ("connect", "open_link", "edit", "delete", "key_setup")
    ):
        problems.append("a machine action is available without a selection")
    if available["open_link"] and not machine.links:
        problems.append("O is available for a machine without links")
    if available["refresh"] and (not state.checker or state.resolves):
        problems.append("R is available without a checker or while resolving")
    return problems


def bypasses(state: Browser, acted: set[str]) -> list[str]:
    """Actions that start something although check_action did not say True;
    the actions that started something when it did go into `acted`."""
    found: list[str] = []
    for name in GUARDED:
        stage = Stage(state)
        available = stage.check_action(name, ()) is True
        getattr(stage, f"action_{name}")()
        if ACTING.intersection(stage.effects):
            if available:
                acted.add(name)
            else:
                found.append(f"{name}: {stage.effects}")
    return found


def test_availability_table_holds_in_every_state() -> None:
    """Proved over browser_states(): 15,872 states, every flag check_action reads."""
    count = 0
    for state in browser_states():
        count += 1
        assert availability_violations(state) == [], state
    assert count == 31 * 2**9


def test_no_action_starts_anything_check_action_refuses() -> None:
    """Proved over browser_states(); each action also acts in some state, so
    the property is not vacuous."""
    acted: set[str] = set()
    with stand_in_screens():
        for state in browser_states():
            assert bypasses(state, acted) == [], state
    assert acted == set(GUARDED)


# --- K's lookup answer --------------------------------------------------------


class LookupStage(Stage):
    on_key_target_resolved = SSHWorkbenchApp.on_key_target_resolved

    def __init__(self, state: Browser, closed: bool, running: bool) -> None:
        super().__init__(state)
        self._status_closed = Event()
        if closed:
            self._status_closed.set()
        self.is_running = running
        self.opened: list[tuple[Machine, object]] = []

    def _open_key_setup(self, machine, target) -> None:
        self.opened.append((machine, target))


def lookup_violations(
    state: Browser, closed: bool, running: bool, waiting, current: bool
) -> list[str]:
    stage = LookupStage(state, closed, running)
    stage._key_waiting = waiting
    stage._key_lookup = 5
    target = AliasTarget("garden.example", 22, False)
    stage.on_key_target_resolved(KeyTargetResolved(5 if current else 4, target))
    index = stage._selected_index()
    expected = (
        not closed
        and running
        and waiting is not None
        and current
        and index is not None
        and state.machines[index] == waiting
        and stage.check_action("key_setup", ()) is True
    )
    problems = []
    if stage.opened != ([(waiting, target)] if expected else []):
        problems.append(f"opened {stage.opened}, expected {expected}")
    if not closed and running and current and stage._key_waiting is not None:
        problems.append("the latest answer left the wait in place")
    if not current and stage._key_waiting != waiting:
        problems.append("an earlier answer changed the wait")
    return problems


def lookup_states() -> Iterator[tuple]:
    alias = Machine("garden-demo", "Garden demo", alias="garden-host")
    edited = replace(alias, name="Garden demo, edited")
    for machine, index, missing, connecting, modal, config in product(
        (alias, edited),
        (None, 0),
        ({}, {"garden-host": None}),
        (False, True),
        (False, True),
        (False, True),
    ):
        state = Browser(
            (machine, OTHER),
            index,
            missing,
            connecting,
            False,
            2 if modal else 1,
            config,
            True,
            0,
            False,
            False,
            False,
        )
        for closed, running, waiting, current in product(
            (False, True), (False, True), (None, alias, edited), (False, True)
        ):
            yield state, closed, running, waiting, current


def test_only_the_latest_lookup_for_the_same_machine_opens_key_setup() -> None:
    """Proved over lookup_states(): 1,536 combinations."""
    count = 0
    for case in lookup_states():
        count += 1
        assert lookup_violations(*case) == [], case
    assert count == 1536


# --- Key setup's handoff: steps, errors, Ctrl+C, save ----------------------


def key_blob(seed: int) -> str:
    import base64
    import struct

    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


FICTIONAL_KEY = PublicKey("ssh-ed25519", key_blob(9), "fictional")
# Never created: the native steps and key reads are stand-ins.
FOLDER = Path(Path.cwd().anchor, "fictional", ".ssh")
KEY_ALIAS = Machine("garden-demo", "Garden demo", alias="garden-host")
KEY_OWN = Machine(
    "box", "Box", user="dev", addresses=("192.0.2.60",), key=str(FOLDER / "id_box")
)
KEY_NONE = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
# One of each class the code tells apart: success, failure, each interrupted
# status, a KeyboardInterrupt, a launch error, and a Ctrl+C during the step.
OUTCOMES = (
    ("status", 0),
    ("status", 1),
    ("status", 255),
    ("status", -signal.SIGINT),
    ("status", 0xC000013A),
    ("status", 0xFFFFFFFF),
    ("raise", "KeyboardInterrupt"),
    ("raise", "SSHLaunchError"),
    ("ctrl-c", 0),
    ("ctrl-c", 1),
)
CLEAN = ("status", 0)


@dataclass
class KeyTrace:
    ctrl_c: int = 0
    steps: list[tuple[str, int, tuple]] = field(default_factory=list)
    handoff: list[str] = field(default_factory=list)
    saves: list[list[Machine]] = field(default_factory=list)
    save_problem: str | None = None
    results: list[tuple[str, Glyph]] = field(default_factory=list)


class KeyStage:
    """SSHWorkbenchApp's key setup code on a stand-in. Its suspend block
    behaves as Textual 8.2.8's: the terminal comes back only when the block
    exits normally."""

    _run_key_setup = SSHWorkbenchApp._run_key_setup
    _key_steps = SSHWorkbenchApp._key_steps
    _hand_off = SSHWorkbenchApp._hand_off
    _online_address = SSHWorkbenchApp._online_address

    def __init__(self, machine: Machine, choose, trace: KeyTrace) -> None:
        self.machines = (OTHER, machine)
        self._online: dict[str, str] = {}
        self._connecting = False
        self.choose = choose
        self.trace = trace

    def query_one(self, kind):
        return SimpleNamespace(focus=lambda: None)

    def refresh_bindings(self) -> None:
        pass

    @contextmanager
    def suspend(self) -> Iterator[None]:
        if not self.choose((True, False)):
            raise SuspendNotSupported()
        self.trace.handoff.append("suspend")
        yield
        if self.choose((False, True)):
            # Windows delivers Ctrl+C on a thread of its own, possibly late.
            self.trace.ctrl_c += 1
        self.trace.handoff.append("resume")

    def _save(self, machines, select, retry="save"):
        self.trace.saves.append(list(machines))
        self.trace.save_problem = self.choose((None, "Could not save: fictional."))
        return self.trace.save_problem

    def _show_key_result(self, machine, message, glyph) -> None:
        self.trace.results.append((message, glyph))


@contextmanager
def key_boundaries(choose, trace: KeyTrace) -> Iterator[None]:
    """The native tools, key reads and Ctrl+C as choice points."""

    def run_native(arguments: list[str], name: str = "SSH") -> int:
        step = (
            "keygen"
            if arguments[0] == "ssh-keygen"
            else ("test" if arguments[-1] == "exit" else "install")
        )
        outcome = choose(OUTCOMES)
        trace.steps.append((step, trace.ctrl_c, outcome))
        kind, value = outcome
        if kind == "raise":
            if value == "KeyboardInterrupt":
                raise KeyboardInterrupt
            raise SSHLaunchError("Could not start SSH. Fictional.")
        if kind == "ctrl-c":
            trace.ctrl_c += 1
        return value

    def find_ssh() -> str:
        found = choose(("ok", "ctrl-c", "error"))
        if found == "error":
            raise SSHLaunchError("SSH not found. Install OpenSSH and add it to PATH.")
        if found == "ctrl-c":
            trace.ctrl_c += 1
        return "ssh"

    def read_public_key(path: Path) -> PublicKey:
        assert path.name.endswith(".pub"), path
        if choose(("ok", "error")) == "error":
            raise KeySetupError(f"Could not read {path.name}; nothing was installed.")
        return FICTIONAL_KEY

    def keygen_arguments(path: Path, machine_id: str) -> list[str]:
        if choose(("ok", "error")) == "error":
            raise KeySetupError("Invalid machine ID for a new key.")
        return ["ssh-keygen", "-f", str(path)]

    def note(line: str) -> None:
        if choose((False, True)):
            trace.ctrl_c += 1

    with ExitStack() as stack:
        for name, value in (
            ("run_native", run_native),
            ("find_ssh", find_ssh),
            ("read_public_key", read_public_key),
            ("keygen_arguments", keygen_arguments),
            ("_note", note),
            ("ctrl_c_count", lambda: trace.ctrl_c),
            ("_home", lambda: None),
        ):
            stack.enter_context(patch.object(app_module, name, value))
        yield


def key_setup_violations(choose) -> list[str]:
    """Run one path of K's plan through _run_key_setup; return the rules it breaks."""
    machine = choose((KEY_ALIAS, KEY_OWN, KEY_NONE))
    if machine is KEY_OWN:
        private, create, hint, failed_hint = FOLDER / "id_box", False, None, None
    else:
        create = choose((False, True))
        private = choose(
            (FOLDER / "id_ed25519_box", FOLDER / "id%box")
            if machine is KEY_NONE
            else (FOLDER / "id_ed25519_box",)
        )
        hint = choose((None, "Fictional hint."))
        failed_hint = choose((None, "Fictional failed hint."))
    windows = choose((False, True))
    plan = KeyPlan(
        KeyChoice(private, "fictional", create, None, hint, failed_hint), windows
    )
    trace = KeyTrace()
    stage = KeyStage(machine, choose, trace)
    problems: list[str] = []
    with key_boundaries(choose, trace):
        try:
            stage._run_key_setup(1, machine, plan)
        except BaseException as error:  # noqa: BLE001 - the property itself
            return [f"escaped: {error!r}"]
    # Errors stay inside the handoff, and the terminal always comes back.
    if trace.handoff not in ([], ["suspend", "resume"]):
        problems.append(f"handoff {trace.handoff}")
    if stage._connecting:
        problems.append("still connecting")
    if len(trace.results) != 1:
        problems.append(f"{len(trace.results)} results")
        return problems
    message, glyph = trace.results[0]
    # The steps run in order, each only after the one before passed, and none
    # after a Ctrl+C reached Workbench.
    order = [*(["keygen"] if create else []), "install", "test"]
    names = [name for name, _, _ in trace.steps]
    if names != order[: len(names)]:
        problems.append(f"steps {names}")
    if any(seen for _, seen, _ in trace.steps):
        problems.append("a step started after Ctrl+C")
    if any(outcome != CLEAN for _, _, outcome in trace.steps[:-1]):
        problems.append("a step started after one that did not pass")
    # Only a clean login test with no Ctrl+C anywhere counts as working; only
    # then is a new key saved, and only for a direct machine without one.
    works = bool(trace.steps) and trace.steps[-1][::2] == ("test", CLEAN)
    works = works and trace.ctrl_c == 0
    saves = machine is KEY_NONE and works
    if bool(trace.saves) != saves:
        problems.append(f"saved {bool(trace.saves)}, works {works}")
    if trace.saves and trace.saves != [[OTHER, replace(machine, key=str(private))]]:
        problems.append(f"saved {trace.saves}")
    success = works and trace.save_problem is None
    if (glyph is Glyph.SUCCESS) != success:
        problems.append(f"glyph {glyph} for works={works}")
    if "nothing was installed" in message and "install" in names:
        problems.append("says nothing was installed after the install ran")
    return problems


def test_key_setup_handoff_on_every_path() -> None:
    """Proved over every path of key_setup_violations' choices; see the
    proof script for the path count."""
    failures: list[str] = []

    def run(choose) -> None:
        problems = key_setup_violations(choose)
        if problems and len(failures) < 5:
            failures.append(str(problems))

    paths = explore(run)
    assert failures == []
    assert paths == 2091


def test_explore_visits_every_path_once() -> None:
    """The enumerator itself: dependent choices, each path exactly once."""
    seen: list[tuple] = []

    def run(choose) -> None:
        first = choose((0, 1, 2))
        second = choose(("a", "b")) if first else None
        third = choose((True, False, None, 7))
        seen.append((first, second, third))

    assert explore(run) == len(seen) == len(set(seen)) == 4 + 2 * 2 * 4


# --- The keys K offers ---------------------------------------------------------

BOX_ID = "box"
NEW = "id_ed25519_box"
# Folder entries: a private file, a valid .pub or a .pub that is not a key.
ENTRIES = {
    NEW: "private",
    f"{NEW}.pub": "pub",
    "id_a": "private",
    "id_a.pub": "pub",
    "id_b.pub": "junk",
    "id_c": "private",
    "id_d.pub": "pub",
    "id_e.pub": "junk",
    "id_e": "private",
}
IDENTITY_VALUES = (
    "~/.ssh/id_a",
    "~/.ssh/id_a.pub",
    "~/.ssh/id_c",
    f"~/.ssh/{NEW}",
    f"~/.ssh/{NEW}.pub",
    "~/.ssh/id_d.pub",
    "~/.ssh/id_e",
    "~/.ssh/id_missing",
    "%d/.ssh/id_a",
    "relative/id_a",
)


def fill_folder(folder: Path, names: Sequence[str]) -> None:
    folder.mkdir()
    for name in names:
        kind = ENTRIES[name]
        text = (
            f"ssh-ed25519 {key_blob(len(name))} fictional\n"
            if kind == "pub"
            else ("not a key\n" if kind == "junk" else "fictional private half\n")
        )
        (folder / name).write_text(text, encoding="ascii")


_OPENED: list[str] | None = None


def _audit(event: str, arguments: tuple) -> None:
    if _OPENED is not None and event == "open":
        _OPENED.append(os.fsdecode(arguments[0]) if arguments[0] is not None else "")


_HOOKED = False


@contextmanager
def recording_opens() -> Iterator[list[str]]:
    """Every file opened inside the block, through Python's audit hooks."""
    global _OPENED, _HOOKED
    if not _HOOKED:
        sys.addaudithook(_audit)
        _HOOKED = True
    _OPENED = []
    try:
        yield _OPENED
    finally:
        _OPENED = None


def key_choice_violations(
    folder: Path, machine: Machine, target: AliasTarget | None
) -> list[str]:
    """What K's choices for one folder and ssh -G answer break."""
    problems: list[str] = []
    with recording_opens() as opened:
        try:
            choices = SSHWorkbenchApp._key_choices(None, machine, target, folder)
        except KeySetupError:
            choices = None
        app_module._unlisted_keys(target, folder)
    if any(not path.endswith(".pub") for path in opened):
        problems.append(f"opened {opened}")
    if choices is None:
        return problems
    privates = [choice.private for choice in choices]
    if len(set(privates)) != len(privates):
        problems.append(f"a key is offered twice: {privates}")
    for choice in choices:
        pub = choice.private.with_name(f"{choice.private.name}.pub")
        if choice.create:
            if choice.private != folder / NEW:
                problems.append(f"Create names {choice.private.name}")
            if os.path.lexists(choice.private) or os.path.lexists(pub):
                problems.append(f"Create names an existing file: {choice.private}")
        else:
            text = pub.read_text("ascii") if pub.is_file() else ""
            if parse_public_key(text) is None:
                problems.append(f"{choice.private.name} has no valid .pub")
    if sum(choice.create for choice in choices) > 1:
        problems.append("Create is offered twice")
    return problems


def key_machines(folder: Path) -> tuple[Machine, ...]:
    return (
        Machine(BOX_ID, "Box", alias="box-host"),
        Machine(BOX_ID, "Box", addresses=("192.0.2.60",)),
        Machine(BOX_ID, "Box", addresses=("192.0.2.60",), key=str(folder / "id_a")),
    )


@settings(suppress_health_check=[HealthCheck.too_slow])
@given(
    names=st.sets(st.sampled_from(sorted(ENTRIES))),
    values=st.lists(st.sampled_from(IDENTITY_VALUES), max_size=6),
    target_kind=st.sampled_from(("none", "named", "only")),
    which=st.integers(0, 2),
)
def test_key_choices_read_only_pub_files_and_never_create_over_a_file(
    names: set[str], values: list[str], target_kind: str, which: int
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / ".ssh"
        fill_folder(folder, sorted(names))
        target = (
            None
            if target_kind == "none"
            else AliasTarget(
                "box.example", 22, False, "", tuple(values), target_kind == "only"
            )
        )
        machine = key_machines(folder)[which]
        assert key_choice_violations(folder, machine, target) == []


# --- A, E, U and X: what a save writes ----------------------------------------

POOL = (
    Machine("box-a", "Box A", addresses=("192.0.2.11",)),
    Machine("box-b", "Box B", alias="garden-b", links=LINKS[:1]),
    Machine("box-c", "Box C", addresses=("192.0.2.13",), export_alias=True),
)
NEW_IDS = ("box-a", "box-b", "box-new")
SAVE_OUTCOMES = ("ok", "save-error", "changed")


def lists_of(pool: Sequence[Machine], sizes: range) -> list[tuple[Machine, ...]]:
    from itertools import permutations

    return [chosen for size in sizes for chosen in permutations(pool, size)]


class SaveStage(Stage):
    """The A, E, U and X code with the real _save and _save_one; the file
    write, the export write, the form and the rebuild are recorded."""

    _save = SSHWorkbenchApp._save
    _save_one = SSHWorkbenchApp._save_one
    _write_exports = SSHWorkbenchApp._write_exports
    _form = SSHWorkbenchApp._form

    def __init__(self, machines: tuple[Machine, ...], index: int) -> None:
        super().__init__(
            Browser(
                machines,
                index,
                {},
                False,
                False,
                1,
                True,
                False,
                0,
                False,
                False,
                False,
            )
        )
        self.file_text = text_of(machines)
        self.config_supplied = True
        self._export_problem = None
        self._include_offer = False
        self.pushed: list[tuple] = []
        self.results: list[tuple[str, Glyph]] = []
        self.rebuilds: list[int] = []
        self.reloads: list[str] = []

    def push_screen(self, screen, callback=None) -> None:
        self.pushed.append((screen, callback))

    def call_later(self, function, *arguments) -> None:
        assert function == self._rebuild
        self.rebuilds.append(arguments[0])

    def _rebuild(self, select: int) -> None:
        raise AssertionError("the rebuild runs later, never inside the save")

    def _show_result(self, message: str, glyph: Glyph) -> None:
        self.results.append((message, glyph))

    def _reload_after_outside_change(self, retry: str) -> str:
        self.reloads.append(retry)
        return f"changed outside Workbench; {retry} again."

    def _forget_alias(self, alias: str) -> None:
        del self._missing[alias]


@contextmanager
def save_boundaries(run: SimpleNamespace) -> Iterator[None]:
    """The file and export writes as records; run.outcome says how the file
    write ends. Entered once for many cases: patching is the slow part."""
    from ssh_workbench.store import FileChangedError, SaveError

    def save_machines(path, machines, expected, *, backup_failed=None):
        if run.outcome == "save-error":
            raise SaveError("Could not save the machine file: fictional.")
        if run.outcome == "changed":
            raise FileChangedError("The machine file changed outside Workbench.")
        run.writes.append(list(machines))
        return text_of(tuple(machines))

    def form(machine, **keywords):
        return SimpleNamespace(machine=machine, **keywords)

    with ExitStack() as stack:
        for name, value in (
            ("save_machines", save_machines),
            (
                "write_exports",
                lambda folder, machines, path: run.exports.append(machines),
            ),
            ("ssh_folder", lambda: FOLDER),
            ("host_names", lambda folder, skip=None: ()),
            ("MachineForm", form),
            ("ConfirmDelete", lambda machine, warning: ("ConfirmDelete", machine)),
        ):
            stack.enter_context(patch.object(app_module, name, value))
        yield


@cache
def text_of(machines: tuple[Machine, ...]) -> str:
    return format_machines(machines)


def run_save(run: SimpleNamespace, case: tuple):
    """Press A, E, U or X on `start`, let the file become `current` (a reload
    after an outside change), then answer the form or the question. Returns
    (stage, expected), or None when the form refuses the id; the writes are
    in run."""
    action, start, index, current, new_id, run.outcome = case
    run.writes, run.exports = [], []
    stage = SaveStage(start, index)
    if action == "update_alias":
        stage._missing = {start[index].alias: "garden-new"}
        stage.action_update_alias()
        changed = replace(start[index], alias="garden-new")
        expected = [*start[:index], changed, *start[index + 1 :]]
    else:
        getattr(stage, f"action_{action}")()
        ((screen, callback),) = stage.pushed
        stage.machines = tuple(current)
        stage.file_text = text_of(current)
        if action == "delete":
            callback(True)
            expected = [m for m in current if m.id != start[index].id]
        else:
            if new_id in screen.ids_in_use():
                return None
            original = screen.machine
            base = original or Machine(new_id, "New", addresses=("192.0.2.99",))
            made = replace(base, id=new_id, name="Saved name")
            assert screen.save(made) is None or run.outcome != "ok"
            ids = [m.id for m in current]
            if original is not None and original.id in ids:
                position = ids.index(original.id)
                expected = [*current[:position], made, *current[position + 1 :]]
            else:
                expected = [*current, made]
    return stage, expected


def save_cases(largest: int = 3) -> Iterator[tuple]:
    """A, E, U and X on every order of 1 to 3 pool machines and each selection;
    the file reloaded as every order of 0 to `largest` of them."""
    for start in lists_of(POOL, range(1, 4)):
        for index in range(len(start)):
            for outcome in SAVE_OUTCOMES:
                if start[index].alias is not None:
                    yield "update_alias", start, index, start, "", outcome
                for current in lists_of(POOL, range(largest + 1)):
                    yield "delete", start, index, current, "", outcome
                    for new_id in NEW_IDS:
                        yield "add", start, index, current, new_id, outcome
                        yield "edit", start, index, current, new_id, outcome


def save_violations(run: SimpleNamespace, case: tuple) -> list[str]:
    action, start, index, current, new_id, outcome = case
    ran = run_save(run, case)
    if ran is None:
        return []
    stage, expected = ran
    writes, exports = run.writes, run.exports
    problems: list[str] = []
    if outcome != "ok":
        # Nothing written: the list stays as loaded and no export is rewritten.
        if writes or exports or stage.rebuilds:
            problems.append("a failed save wrote or rebuilt")
        if list(stage.machines) != list(current):
            problems.append("a failed save changed the list in memory")
        if action in ("edit", "add") and stage.results:
            problems.append("a failed form save showed a result")
        return problems
    if writes != [expected]:
        problems.append(f"wrote {writes}, expected {expected}")
        return problems
    ids = [machine.id for machine in expected]
    if len(set(ids)) != len(ids):
        problems.append(f"duplicate ids {ids}")
    if read_back(text_of(tuple(expected))) != expected:
        problems.append("the saved text does not read back as the saved list")
    if list(stage.machines) != expected or exports != [tuple(expected)]:
        problems.append("machines or exports differ from the file")
    if len(stage.rebuilds) != 1:
        problems.append(f"{len(stage.rebuilds)} rebuilds")
    return problems


@cache
def read_back(text: str) -> list[Machine]:
    return parse_machines(text)


def test_saves_change_only_the_chosen_machine_and_read_back() -> None:
    """Proved over save_cases(2): every order of up to 3 fictional machines,
    each selection, every outside reload of up to 2, each new id and outcome.
    The proof script runs save_cases(3)."""
    count = 0
    run = SimpleNamespace()
    with save_boundaries(run):
        for case in save_cases(2):
            count += 1
            assert save_violations(run, case) == [], case
    assert count == 6_963


# --- O: one browser request at a time, off the UI thread, exact URL -----------

LINK_MACHINES = (
    Machine("box-one", "Box one", addresses=("192.0.2.21",), links=LINKS[:1]),
    Machine("box-two", "Box two", alias="garden-two", links=LINKS),
    Machine("box-none", "Box none", addresses=("192.0.2.23",)),
)


class LinkStage(Stage):
    """O's request code (action_open_link to on_link_finished and on_unmount)
    on a stand-in: threads, the picker and the message queue are recorded and
    run only when the explored sequence says so."""

    _open_machine_link = SSHWorkbenchApp._open_machine_link
    _launch_link = SSHWorkbenchApp._launch_link
    on_link_finished = SSHWorkbenchApp.on_link_finished
    on_unmount = SSHWorkbenchApp.on_unmount

    def __init__(self, choose) -> None:
        super().__init__(
            Browser(
                LINK_MACHINES,
                0,
                {},
                False,
                False,
                1,
                True,
                False,
                0,
                False,
                False,
                False,
            )
        )
        self.choose = choose
        self.index = 0
        self.is_running = True
        self._status_closed = Event()
        self.picker = None
        self.threads: list[tuple] = []
        self.queue: list = []
        self.shown: list[tuple] = []
        self.event = ""

    def _machine_list(self):
        return SimpleNamespace(index=self.index)

    def push_screen(self, screen, callback=None) -> None:
        self.screen_stack.append(screen)
        self.picker = (self.machines[self.index], callback)

    def post_message(self, message) -> None:
        if self.choose((False, True)):
            raise RuntimeError("Event loop is closed")
        self.queue.append(message)

    def _show_link_result(self, request, result, glyph) -> None:
        self.shown.append((request, result, glyph))


def link_violations(choose, depth: int) -> list[str]:
    from ssh_workbench.links import LinkResult

    stage = LinkStage(choose)
    opened: list[tuple[str, str]] = []
    problems: list[str] = []
    expected: dict[int, Link] = {}

    class FakeThread:
        def __init__(self, target, args, daemon) -> None:
            self.run = lambda: target(*args)
            self.request = args[0]
            assert daemon

        def start(self) -> None:
            if choose((False, True)):
                raise RuntimeError("can't start new thread")
            stage.threads.append((self, stage.event))

    running: list = []

    def open_link(url):
        opened.append((stage.event, url))
        if stage._links_closed.is_set():
            problems.append("the opener ran after unmount")
        if not running or url is not running[-1].link.url:
            problems.append(f"the opener got {url!r}, not its request's URL")
        result = choose((LinkResult.ACCEPTED, LinkResult.FAILED, "raise"))
        if result == "raise":
            raise OSError("fictional opener error")
        return result

    with ExitStack() as stack:
        stack.enter_context(patch.object(app_module, "Thread", FakeThread))
        stack.enter_context(patch.object(app_module, "open_link", open_link))
        stack.enter_context(
            patch.object(app_module, "LinkPicker", lambda machine: "LinkPicker")
        )
        closed = False
        for _ in range(depth):
            events: list[tuple] = [("unmount",)]
            if stage.picker is None:
                events += [("press", index) for index in range(len(LINK_MACHINES))]
            else:
                machine = stage.picker[0]
                events += [("pick", link) for link in (*machine.links, None)]
            events += [("run", number) for number in range(len(stage.threads))]
            events += [("deliver", number) for number in range(len(stage.queue))]
            event = choose(events)
            stage.event = event[0]
            before_threads = len(stage.threads)
            before_shown = len(stage.shown)
            pending = stage._link_request
            if event[0] == "unmount":
                stage.on_unmount()
                closed = True
            elif event[0] == "press":
                stage.index = event[1]
                machine = LINK_MACHINES[event[1]]
                if len(machine.links) == 1:
                    expected[id(machine)] = machine.links[0]
                stage.action_open_link()
            elif event[0] == "pick":
                machine, callback = stage.picker
                stage.picker = None
                stage.screen_stack.pop()
                if event[1] is not None:
                    expected[id(machine)] = event[1]
                callback(event[1])
            elif event[0] == "run":
                thread, _ = stage.threads.pop(event[1])
                running.append(thread.request)
                thread.run()
            else:
                message = stage.queue.pop(event[1])
                stage.on_link_finished(message)
                if message.request is pending and stage._link_request is None:
                    result = stage.shown[-1]
                    opened_glyph = message.result is LinkResult.ACCEPTED
                    if (result[2] is Glyph.OPENED) != opened_glyph:
                        problems.append("glyph does not match the opener's answer")
            started = stage.threads[before_threads:]
            if started:
                thread = started[0][0]
                request = thread.request
                if pending is not None:
                    problems.append(f"a second request started during {pending}")
                if request.link != expected.get(id(request.machine)):
                    problems.append(f"started {request.link}, chosen elsewhere")
                if request.machine is not LINK_MACHINES[stage.index]:
                    problems.append("started for a machine that is not selected")
            if stage._link_request is not None and (
                not started and stage._link_request is not pending
            ):
                problems.append("the pending request changed without a start")
            if len(started) > 1:
                problems.append("two threads from one event")
            if closed and (
                started or len(stage.shown) > before_shown or stage._link_request
            ):
                problems.append(f"{event} acted after unmount")
            if event[0] == "deliver" and len(stage.shown) > before_shown:
                if message.request is not pending:
                    problems.append("a stale answer was shown")
            if event[0] == "deliver" and not closed and message.request is not pending:
                # Every request is answered once, and a newer one starts only
                # after that answer: on_link_finished's identity check is a
                # second guard, never the first.
                problems.append("an answer arrived for a request no longer pending")
    for event, _url in opened:
        if event != "run":
            problems.append(f"the opener ran on {event}, not on its thread")
    return problems


def test_link_requests_one_at_a_time_off_the_ui_thread() -> None:
    """Bounded: every sequence of 4 events (O on each machine, a picker answer,
    a thread run, a delivery, unmount) with every thread-start, opener and
    post outcome; the proof script goes to 7."""
    failures: list[str] = []

    def run(choose) -> None:
        problems = link_violations(choose, 4)
        if problems and len(failures) < 5:
            failures.append(str(problems))

    paths = explore(run)
    assert failures == []
    assert paths == 981


# --- X: what a delete writes ---------------------------------------------------


def numbered(count: int) -> list[Machine]:
    return [
        Machine(f"box-{number}", f"Box {number}", addresses=(f"192.0.2.{number + 10}",))
        for number in range(count)
    ]


def gate_examples(count: int) -> int:
    """count under the derandomized gate profile, the profile's own otherwise."""
    if settings.get_current_profile_name() == "gate":
        return count
    return settings.default.max_examples


@st.composite
def delete_cases(draw):
    count = draw(st.integers(1, 4))
    index = draw(st.integers(0, count - 1))
    answer = draw(st.sampled_from(("y", "n", "escape")))
    outside = draw(st.none() | st.permutations(range(count)))
    drop = outside is not None and draw(st.booleans())
    if drop:
        outside = [number for number in outside if number != index]
    return count, index, answer, outside


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions", "no_app_connections")
@settings(
    max_examples=gate_examples(3),
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(case=delete_cases())
async def test_delete_writes_only_the_confirmed_removal(case) -> None:
    count, index, answer, outside = case
    machines = numbered(count)
    with (
        tempfile.TemporaryDirectory() as temporary,
        patch.dict(os.environ, {"SSH_WORKBENCH_SSH_DIR": str(Path(temporary) / "ssh")}),
    ):
        path = Path(temporary) / "machines.toml"
        path.write_text(format_machines(machines), encoding="utf-8")
        loaded, text = read_machines(path)
        app = SSHWorkbenchApp(loaded, path, text)
        async with app.run_test(size=(100, 30)) as pilot:
            app._machine_list().index = index
            await wait_for(pilot, lambda: app._selected_index() == index)
            await pilot.press("x")
            await wait_for(
                pilot,
                lambda: isinstance(app.screen, ConfirmDelete) and app.screen.is_mounted,
            )
            changed = None
            if outside is not None:
                changed = format_machines([machines[number] for number in outside])
                if changed == text:
                    changed = None
                else:
                    path.write_text(changed, encoding="utf-8")
            before = path.read_bytes()
            await pilot.press(answer)
            await wait_for(
                pilot,
                lambda: (
                    len(app.screen_stack) == 1
                    and not app._rebuilding
                    and (answer != "y" or app.result.connection.message)
                ),
            )
            await pilot.pause()
            after = path.read_bytes()
            files = sorted(item.name for item in Path(temporary).iterdir())
            selected = app._selected_index_any()
            reloaded = list(app.machines)
            message = app.result.connection.message
        if answer != "y" or changed is not None:
            # Keeping the machine, or a file changed outside: nothing is written.
            assert after == before
            assert files == ["machines.toml"]
        if answer != "y":
            assert reloaded == machines
        elif changed is not None:
            ids = [machine.id for machine in reloaded]
            assert reloaded == [machines[number] for number in outside]
            assert "changed outside Workbench" in message
            gone = machines[index].id not in ids
            assert selected == (
                None if not ids else 0 if gone else ids.index(machines[index].id)
            )
        else:
            remaining = machines[:index] + machines[index + 1 :]
            assert read_machines(path)[0] == remaining
            assert reloaded == remaining
            assert files == ["machines.toml", "machines.toml.bak"]
            assert (Path(temporary) / "machines.toml.bak").read_bytes() == before
            assert selected == (min(index, len(remaining) - 1) if remaining else None)
