"""Status timers fire after the app stops running and change nothing.

When run_test tears the app down, Textual turns `is_running` False and then
removes the screens one widget at a time while the app's timers still fire.
For any machines, any animation level and any run of timer rounds and
animation ticks with at least one tick, fired at any step of that removal, no
round starts, the spinner frame does not move and nothing raises.
"""

import threading

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual import events

from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine
from ssh_workbench.status import State

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

ADDRESSES = ("192.0.2.10", "192.0.2.20", "198.51.100.7", "2001:db8::5", "lab.example")


class FakeChecker:
    """Answers at once from a fixed set while the app runs; nothing touches
    the network. A check that starts after the app stops running waits for
    `release`, so a round started during shutdown shows up in `_round`
    rather than in results arriving on a half-removed screen."""

    def __init__(self, open_hosts: frozenset[str]) -> None:
        self.open_hosts = open_hosts
        self.app: SSHWorkbenchApp | None = None
        self.release = threading.Event()

    def _hold(self) -> None:
        if self.app is not None and not self.app.is_running:
            self.release.wait(10)

    def resolve_alias(self, alias: str) -> None:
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


# Every run holds a tick, so even the gate's few examples reach the spinner.
FIRED = st.lists(st.sampled_from(["round", "tick"]), max_size=5).flatmap(
    lambda fired: st.integers(0, len(fired)).map(
        lambda at: [*fired[:at], "tick", *fired[at:]]
    )
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    machines=direct_machines(),
    open_hosts=st.frozensets(st.sampled_from(ADDRESSES)),
    level=st.sampled_from(["full", "basic"]),
    fired=FIRED,
    step=st.integers(0, 8),
)
async def test_timers_fired_during_shutdown_change_nothing(
    machines: tuple[Machine, ...],
    open_hosts: frozenset[str],
    level: str,
    fired: list[str],
    step: int,
) -> None:
    checker = FakeChecker(open_hosts)
    app = SSHWorkbenchApp(machines, checker=checker)
    checker.app = app
    app.animation_level = level
    unmounts: list[int] = []
    seen: list[tuple[int, int, int, int]] = []
    errors: list[Exception] = []

    def during_shutdown(message: events.Event) -> None:
        if app.is_running or not isinstance(message, events.Unmount):
            return
        unmounts.append(len(unmounts))
        if len(unmounts) - 1 != step:
            return
        before = (app._round, app._frame)
        for name in fired:
            try:
                if name == "round":
                    app._timer_round()
                else:
                    app._tick_animation()
            except Exception as error:
                errors.append(error)
        seen.append((*before, app._round, app._frame))

    try:
        async with app.run_test(message_hook=during_shutdown) as pilot:
            # Every check has answered, so a timer round is free to start one.
            await wait_for(
                pilot,
                lambda: (
                    len(app.query(StatusSymbol)) == len(machines)
                    and all(
                        s.state is not State.CHECKING for s in app.query(StatusSymbol)
                    )
                ),
            )
            settled = (app._round, app._frame)
    finally:
        checker.release.set()
    assert len(seen) == 1, (
        f"only {len(unmounts)} unmounts after is_running turned False"
    )
    assert errors == []
    round_before, frame_before, round_after, frame_after = seen[0]
    assert (round_after, frame_after) == (round_before, frame_before)
    assert app._round == settled[0]
