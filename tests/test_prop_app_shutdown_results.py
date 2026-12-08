"""Status results, link results and rebuilds handled after the app stops
running change nothing.

When run_test tears the app down, Textual turns `is_running` False and then
removes the screens one widget at a time while the app still handles
messages and `call_later` callbacks. Whatever arrives at any step of that
removal (any status result, current or stale, for any machine, any link
result for the pending request or another, a rebuild for any selection) is
ignored: the recorded state stays as it was, nothing is drawn or recomposed,
and nothing raises.
"""

import asyncio
import threading
from collections.abc import Callable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual import events

from ssh_workbench import app as app_module
from ssh_workbench.app import (
    LinkFinished,
    LinkRequest,
    MachinePanes,
    SSHWorkbenchApp,
    StatusFinished,
    StatusSymbol,
)
from ssh_workbench.config import Link, Machine
from ssh_workbench.links import LinkResult
from ssh_workbench.status import AliasTarget, MachineStatus, State

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

ADDRESSES = ("192.0.2.10", "192.0.2.20", "198.51.100.7", "2001:db8::5", "lab.example")
LINKS = (
    Link("Repository", "https://example.com/repo.git"),
    Link("Docs", "https://example.com/docs?page=1#top"),
    Link("Dashboard", "http://dashboard.example:8080/"),
)


class FakeChecker:
    """Answers at once from a fixed set while the app runs; nothing touches
    the network. A check that starts after the app stops running waits for
    `release`, so only the results a test delivers arrive during shutdown."""

    def __init__(self, open_hosts: frozenset[str] = frozenset()) -> None:
        self.open_hosts = open_hosts
        self.app: SSHWorkbenchApp | None = None
        self.release = threading.Event()

    def _hold(self) -> None:
        if self.app is not None and not self.app.is_running:
            self.release.wait(10)

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self._hold()
        return None

    def port_open(self, host: str, port: int) -> bool:
        self._hold()
        return host in self.open_hosts


@st.composite
def direct_machines(draw: st.DrawFn) -> tuple[Machine, ...]:
    count = draw(st.integers(1, 4))
    return tuple(
        Machine(
            f"m{index}",
            f"Machine {index}",
            addresses=tuple(
                draw(st.lists(st.sampled_from(ADDRESSES), min_size=1, max_size=2))
            ),
        )
        for index in range(count)
    )


def at_shutdown_step(
    app: SSHWorkbenchApp, step: int, act: Callable[[], None]
) -> tuple[Callable[[events.Event], None], list[int]]:
    """A message hook that runs `act` once, at the `step`-th Unmount after
    `is_running` turns False, and the list of Unmounts it has counted."""
    unmounts: list[int] = []

    def hook(message: events.Event) -> None:
        if app.is_running or not isinstance(message, events.Unmount):
            return
        unmounts.append(len(unmounts))
        if len(unmounts) - 1 == step:
            act()

    return hook, unmounts


def checks_done(app: SSHWorkbenchApp, count: int) -> bool:
    symbols = list(app.query(StatusSymbol))
    return len(symbols) == count and all(
        symbol.state is not State.CHECKING for symbol in symbols
    )


status_messages = st.lists(
    st.tuples(
        # Index into the machines; past the end is an id the app does not have.
        st.integers(0, 5),
        st.sampled_from(list(State)),
        st.one_of(st.none(), st.sampled_from(ADDRESSES)),
        # The current round first: that is the one the app would show.
        st.sampled_from([0, -1, 1]),
        st.one_of(st.none(), st.sampled_from(["lab-host", "hop-host"])),
        st.one_of(
            st.none(),
            st.builds(
                AliasTarget,
                st.sampled_from(ADDRESSES),
                st.integers(1, 65535),
                proxied=st.booleans(),
            ),
        ),
    ),
    min_size=1,
    max_size=4,
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    machines=direct_machines(),
    open_hosts=st.frozensets(st.sampled_from(ADDRESSES)),
    messages=status_messages,
    step=st.integers(0, 8),
)
async def test_status_results_during_shutdown_change_nothing(
    machines: tuple[Machine, ...],
    open_hosts: frozenset[str],
    messages: list[tuple],
    step: int,
) -> None:
    checker = FakeChecker(open_hosts)
    app = SSHWorkbenchApp(machines, checker=checker)
    checker.app = app
    seen: list[tuple[object, object]] = []
    errors: list[Exception] = []

    def snapshot() -> tuple[object, ...]:
        symbols = tuple(symbol.state for symbol in app.query(StatusSymbol))
        return (
            dict(app._statuses),
            dict(app._online),
            dict(app._targets),
            app._round,
            symbols,
        )

    def deliver() -> None:
        before = snapshot()
        for index, state, address, offset, alias, target in messages:
            machine_id = machines[index].id if index < len(machines) else "absent"
            message = StatusFinished(
                app._round + offset,
                machine_id,
                MachineStatus(state, address=address),
                alias,
                target if alias is not None else None,
            )
            try:
                app.on_status_finished(message)
            except Exception as error:
                errors.append(error)
        seen.append((before, snapshot()))

    hook, unmounts = at_shutdown_step(app, step, deliver)
    try:
        async with app.run_test(message_hook=hook) as pilot:
            await wait_for(pilot, lambda: checks_done(app, len(machines)))
    finally:
        checker.release.set()
    assert len(seen) == 1, (
        f"only {len(unmounts)} unmounts after is_running turned False"
    )
    assert errors == []
    before, after = seen[0]
    assert after == before


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    link=st.sampled_from(LINKS),
    # True: the request the app is waiting on; False: another one.
    results=st.lists(
        st.tuples(
            st.booleans().map(lambda b: not b), st.sampled_from(list(LinkResult))
        ),
        min_size=1,
        max_size=3,
    ),
    step=st.integers(0, 8),
)
async def test_link_results_during_shutdown_change_nothing(
    link: Link, results: list[tuple[bool, LinkResult]], step: int
) -> None:
    machine = Machine("web", "Web", addresses=("192.0.2.10",), links=(link,))
    release, entered = threading.Event(), threading.Event()

    def open_url(url: str) -> LinkResult:
        entered.set()
        release.wait(10)
        return LinkResult.ACCEPTED

    app = SSHWorkbenchApp((machine,))
    drawn: list[int] = []
    seen: list[tuple[object, object]] = []
    errors: list[Exception] = []
    real_show = app._show_link_result

    def show(*args: object) -> None:
        drawn.append(len(drawn))
        real_show(*args)

    def deliver() -> None:
        pending = app._link_request
        before = (len(drawn), app._link_request)
        for to_pending, result in results:
            request = pending if to_pending else LinkRequest(machine, link, 1)
            try:
                app.on_link_finished(LinkFinished(request, result))
            except Exception as error:
                errors.append(error)
        seen.append((before, (len(drawn), app._link_request)))

    hook, unmounts = at_shutdown_step(app, step, deliver)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "open_link", open_url)
        patch.setattr(app, "_show_link_result", show)
        try:
            async with app.run_test(message_hook=hook) as pilot:
                await pilot.press("o")
                await wait_for(pilot, entered.is_set)
                await wait_for(pilot, lambda: app._link_request is not None)
        finally:
            release.set()
    assert len(seen) == 1, (
        f"only {len(unmounts)} unmounts after is_running turned False"
    )
    assert errors == []
    before, after = seen[0]
    assert before[1] is not None
    assert after == before


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    machines=direct_machines(),
    select=st.integers(-3, 10),
    step=st.integers(0, 8),
)
async def test_a_rebuild_queued_during_shutdown_changes_nothing(
    machines: tuple[Machine, ...], select: int, step: int
) -> None:
    app = SSHWorkbenchApp(machines)
    ran: list[tuple[int, int]] = []
    errors: list[Exception] = []
    recomposed: list[int] = []
    queued: list[asyncio.Task[None]] = []
    real_recompose = MachinePanes.recompose

    async def rebuild() -> None:
        before = app._initial_index
        try:
            await app._rebuild(select)
        except Exception as error:
            errors.append(error)
        ran.append((before, app._initial_index))

    async def recompose(self: MachinePanes) -> None:
        recomposed.append(len(recomposed))
        await real_recompose(self)

    def queue() -> None:
        # A save queues the rebuild; run_test's teardown can reach it while
        # the screens are being removed, or after. The task is kept and
        # awaited, so it runs either way.
        queued.append(asyncio.get_running_loop().create_task(rebuild()))

    hook, unmounts = at_shutdown_step(app, step, queue)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MachinePanes, "recompose", recompose)
        async with app.run_test(message_hook=hook) as pilot:
            await wait_for(pilot, lambda: len(app.query(StatusSymbol)) == len(machines))
        await asyncio.gather(*queued)
    assert len(ran) == 1, f"{len(unmounts)} unmounts, rebuild ran {len(ran)} times"
    assert errors == []
    before, after = ran[0]
    assert after == before
    assert recomposed == []
