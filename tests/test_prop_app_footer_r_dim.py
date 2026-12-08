"""The footer dims R exactly while R would do nothing.

R is refused while a review or ssh -G of any round still runs. The review and
every ssh -G here wait until the test releases them, so the test decides the
order of R presses, timer rounds and answers. Whatever that order, once the
app's threads have reached a release or finished, the screen has told the
footer whether R is refused (by a bindings update, published at the change),
and the footer shows R dimmed when R is refused and lit when it is offered.
"""

import threading

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import footer_ready, wait_for
from textual.widgets import Footer

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.status import AliasTarget

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


class Gate:
    """Holds each call until the test releases it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.held: list[threading.Event] = []
        self.waiting: dict[int, threading.Event] = {}
        self.opened = False

    def pass_through(self) -> None:
        event = threading.Event()
        with self.lock:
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
    def __init__(self, gate: Gate) -> None:
        self.gate = gate

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.gate.pass_through()
        return AliasTarget("192.0.2.99", 22, proxied=False)

    def port_open(self, host: str, port: int) -> bool:
        return False


def r_dimmed(app: SSHWorkbenchApp) -> bool | None:
    """Whether the footer shows R dimmed; None while the footer has no R."""
    keys = app.query_one(Footer).query("FooterKey")
    key = next((key for key in keys if key.action == "refresh"), None)
    return None if key is None else key.has_class("-disabled")


def refused(app: SSHWorkbenchApp) -> bool:
    return app.check_action("refresh", ()) is None


class Told:
    """What the footer was last told: whether R was refused each time the
    screen published a bindings update, which makes the footer redraw."""

    def __init__(self, app: SSHWorkbenchApp) -> None:
        self.refused = refused(app)
        app.screen.bindings_updated_signal.subscribe(
            app.screen, lambda screen: self.update(app), immediate=True
        )

    def update(self, app: SSHWorkbenchApp) -> None:
        self.refused = refused(app)


def footer_agrees(app: SSHWorkbenchApp) -> bool:
    return r_dimmed(app) is (app.check_action("refresh", ()) is None)


async def footer_problem(app: SSHWorkbenchApp, pilot, told: Told, steps) -> str | None:
    """Why the footer does not show R's latest state, or None when it does."""
    state = "refused" if refused(app) else "offered"
    if told.refused is not refused(app):
        return f"After {steps} R is {state}, but the footer was last told otherwise"
    try:
        await wait_for(pilot, lambda: footer_agrees(app))
    except TimeoutError:
        return f"After {steps} R is {state}, but the footer shows {r_dimmed(app)=}"
    return None


STEPS = st.lists(
    st.one_of(
        st.just(("r", 0)),
        st.just(("timer", 0)),
        st.tuples(st.just("release"), st.integers(0, 3)),
    ),
    max_size=5,
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


# The fixed end presses R once every answer is in, whatever came before.
@settings(max_examples=1 if GATE else settings.default.max_examples)
@given(count=st.integers(1, 2), with_direct=st.booleans(), steps=STEPS)
async def test_the_footer_dims_r_exactly_while_r_is_refused(
    count: int, with_direct: bool, steps: list[tuple[str, int]]
) -> None:
    gate = Gate()
    threads = Threads(gate)
    machines = tuple(
        Machine(f"node-{index}", f"Node {index}", alias=f"node-{index}-host")
        for index in range(count)
    ) + ((Machine("box", "Box", addresses=("192.0.2.1",)),) if with_direct else ())
    read = app_module.host_names

    def held_host_names(folder, skip=None):
        # The review reads the Host names first; it waits here.
        gate.pass_through()
        return read(folder, skip=skip)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "Thread", threads.thread_class)
        patch.setattr(app_module, "host_names", held_host_names)
        app = SSHWorkbenchApp(machines, checker=GatedChecker(gate))
        try:
            async with app.run_test() as pilot:
                await wait_for(pilot, lambda: footer_ready(app))
                await wait_for(pilot, threads.settled)
                await wait_for(pilot, lambda: footer_agrees(app))
                told = Told(app)

                async def answer_all() -> None:
                    # Each answer may start the next call, which waits in turn.
                    await wait_for(pilot, threads.settled)
                    while gate.release_all():
                        await wait_for(pilot, threads.settled)

                async def first_problem() -> str | None:
                    done: list[object] = []
                    for step, choice in steps:
                        if step == "r":
                            await pilot.press("r")
                        elif step == "timer":
                            app._timer_round()
                        else:
                            gate.release(choice)
                        done.append((step, choice))
                        await wait_for(pilot, threads.settled)
                        if problem := await footer_problem(app, pilot, told, done):
                            return problem
                    # Then every answer arrives, and R starts a round of its own.
                    for step in ("every answer", "r", "every answer"):
                        if step == "r":
                            await pilot.press("r")
                            await wait_for(pilot, threads.settled)
                        else:
                            await answer_all()
                            await wait_for(
                                pilot, lambda: app.check_action("refresh", ()) is True
                            )
                        done.append(step)
                        if problem := await footer_problem(app, pilot, told, done):
                            return problem
                    return None

                problem = await first_problem()
                assert problem is None, problem
        finally:
            gate.open()
