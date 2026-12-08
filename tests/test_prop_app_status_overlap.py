"""Status rounds never overlap a check still running, and ssh -G never
overlaps itself.

Every port check and every ssh -G answer here waits until the test releases
it, so the test decides the order in which the timer, R and the answers
arrive. Whatever that order:

- a timer round never starts a port check of a host while an earlier check
  of it still runs, so a check slower than the interval still shows its own
  result;
- R never starts ssh -G for an alias while an earlier ssh -G for it, from
  startup or an earlier R, still runs.
"""

import threading
from collections import Counter

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


class Gate:
    """Holds each call until the test releases it and records the calls for
    one key (a host or an alias) that ran at the same time."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.held: list[threading.Event] = []
        self.waiting: dict[int, threading.Event] = {}
        self.running: Counter[str] = Counter()
        self.overlaps: list[str] = []
        self.opened = False

    def pass_through(self, key: str) -> None:
        event = threading.Event()
        with self.lock:
            if self.running[key]:
                self.overlaps.append(key)
            self.running[key] += 1
            if self.opened:
                event.set()
            else:
                self.held.append(event)
            self.waiting[threading.get_ident()] = event
        try:
            assert event.wait(30)
        finally:
            with self.lock:
                self.waiting.pop(threading.get_ident(), None)
                self.running[key] -= 1

    def release(self, choice: int) -> None:
        with self.lock:
            if self.held:
                self.held.pop(choice % len(self.held)).set()

    def release_all(self) -> bool:
        """Release every call waiting now; False when none waits."""
        with self.lock:
            held, self.held = self.held, []
        for event in held:
            event.set()
        return bool(held)

    def open(self) -> None:
        with self.lock:
            self.opened = True
            for event in self.held:
                event.set()
            self.held.clear()

    def parked(self, thread: threading.Thread) -> bool:
        """The thread waits here for a release that has not come."""
        with self.lock:
            event = self.waiting.get(thread.ident or -1)
            return event is not None and not event.is_set()


class Threads:
    """The app's worker threads, recorded as they start."""

    def __init__(self, gate: Gate) -> None:
        self.gate = gate
        self.started: list[threading.Thread] = []
        owner = self

        class Recorded(threading.Thread):
            def start(self) -> None:
                owner.started.append(self)
                super().start()

        self.thread_class = Recorded

    def settled(self) -> bool:
        """Every thread the app started has finished or waits for a release."""
        return all(
            not thread.is_alive() or self.gate.parked(thread) for thread in self.started
        )


class GatedChecker:
    def __init__(self, gate: Gate, hold_ports: bool, hold_aliases: bool) -> None:
        self.gate = gate
        self.hold_ports = hold_ports
        self.hold_aliases = hold_aliases

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        if self.hold_aliases:
            self.gate.pass_through(alias)
        return AliasTarget("192.0.2.99", 22, proxied=False)

    def port_open(self, host: str, port: int) -> bool:
        if self.hold_ports:
            self.gate.pass_through(host)
        return host.endswith("1")


async def answer_all(pilot, gate: Gate, threads: Threads) -> None:
    """Release every held call, and those the answers start, until none waits."""
    await wait_for(pilot, threads.settled)
    while gate.release_all():
        await wait_for(pilot, threads.settled)


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


def direct(count: int) -> tuple[Machine, ...]:
    return tuple(
        Machine(f"box-{index}", f"Box {index}", addresses=(f"192.0.2.{index + 1}",))
        for index in range(count)
    )


def aliased(count: int) -> tuple[Machine, ...]:
    return tuple(
        Machine(f"node-{index}", f"Node {index}", alias=f"node-{index}-host")
        for index in range(count)
    )


RELEASE = st.tuples(st.just("release"), st.integers(0, 3))
TIMER_STEPS = st.lists(st.one_of(st.just(("timer", 0)), RELEASE), max_size=6)
R_STEPS = st.lists(
    st.one_of(st.just(("r", 0)), st.just(("timer", 0)), RELEASE), max_size=6
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


# The fixed end of each test repeats the step right after a round starts.
@settings(max_examples=1 if GATE else settings.default.max_examples)
@given(count=st.integers(1, 3), steps=TIMER_STEPS)
async def test_a_timer_round_never_overlaps_a_port_check_still_running(
    count: int, steps: list[tuple[str, int]]
) -> None:
    gate = Gate()
    threads = Threads(gate)
    machines = direct(count)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "Thread", threads.thread_class)
        app = SSHWorkbenchApp(machines, checker=GatedChecker(gate, True, False))
        try:
            async with app.run_test() as pilot:
                await wait_for(pilot, lambda: len(threads.started) == count)
                await wait_for(pilot, threads.settled)
                # Each step and the overlaps seen once it settled.
                history: list[tuple[object, int]] = []
                for step, choice in steps:
                    if step == "timer":
                        # What the 30-second interval calls.
                        app._timer_round()
                    else:
                        gate.release(choice)
                    await wait_for(pilot, threads.settled)
                    history.append(((step, choice), len(gate.overlaps)))
                # Every check answers and shows its own result; then a timer
                # round starts and the next one comes while its checks run.
                await answer_all(pilot, gate, threads)
                await wait_for(pilot, lambda: State.CHECKING not in symbols(app))
                for _ in range(2):
                    app._timer_round()
                    await wait_for(pilot, threads.settled)
                    history.append(("timer after every answer", len(gate.overlaps)))
                gate.open()
                await wait_for(pilot, threads.settled)
                await wait_for(pilot, lambda: State.CHECKING not in symbols(app))
                assert gate.overlaps == [], history
        finally:
            gate.open()


@settings(max_examples=1 if GATE else settings.default.max_examples)
@given(count=st.integers(1, 2), with_direct=st.booleans(), steps=R_STEPS)
async def test_r_never_starts_ssh_g_beside_an_earlier_one(
    count: int, with_direct: bool, steps: list[tuple[str, int]]
) -> None:
    gate = Gate()
    threads = Threads(gate)
    machines = aliased(count) + (direct(1) if with_direct else ())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "Thread", threads.thread_class)
        app = SSHWorkbenchApp(machines, checker=GatedChecker(gate, False, True))
        try:
            async with app.run_test() as pilot:
                # The startup round: its review, then ssh -G for every alias.
                await wait_for(
                    pilot, lambda: threads.settled() and len(gate.held) == count
                )
                # Each step and the overlaps seen once it settled.
                history: list[tuple[object, int]] = []
                for step, choice in steps:
                    if step == "r":
                        await pilot.press("r")
                    elif step == "timer":
                        app._timer_round()
                    else:
                        gate.release(choice)
                    await wait_for(pilot, threads.settled)
                    history.append(((step, choice), len(gate.overlaps)))
                # Every ssh -G answers; then R starts a round and is pressed
                # again while its ssh -G runs.
                await answer_all(pilot, gate, threads)
                await wait_for(pilot, lambda: app.check_action("refresh", ()) is True)
                for _ in range(2):
                    await pilot.press("r")
                    await wait_for(pilot, threads.settled)
                    history.append(("r after every answer", len(gate.overlaps)))
                gate.open()
                await wait_for(pilot, threads.settled)
                await wait_for(pilot, lambda: State.CHECKING not in symbols(app))
                assert gate.overlaps == [], history
        finally:
            gate.open()
