"""Property: during a status round, Connect keeps the address the last
finished check found online (fix e39b934).

A round sets every machine to Checking until its check finishes. Connect, and
the list row, must keep using the address the last finished check found online,
not fall back to the first address just because a newer check is running.
"""

import asyncio
import threading
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import ListView

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine
from ssh_workbench.status import State

pytestmark = pytest.mark.usefixtures("no_external_actions", "no_app_connections")

# Fictional documentation addresses and names only.
ADDRESSES = (
    "192.0.2.40",
    "198.51.100.7",
    "2001:db8::1",
    "studio.example",
    "10.0.0.1",
)


class HeldChecker:
    """Answers a port check from `open_hosts` once `hold` is set."""

    def __init__(self) -> None:
        self.hold = threading.Event()
        self.open_hosts: frozenset[str] = frozenset()

    def resolve_alias(self, alias: str) -> None:
        return None

    def port_open(self, host: str, port: int) -> bool:
        self.hold.wait(30)
        return host in self.open_hosts


def expected_call(machine: Machine, open_hosts: frozenset[str] | None) -> tuple:
    """launch_ssh's arguments: the first listed address the last finished check
    found open, else none (launch_ssh then picks the first address)."""
    if open_hosts is not None:
        for address in machine.addresses:
            if address in open_hosts:
                return (machine, address)
    return (machine,)


async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause()


def states(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


machine_lists = st.lists(
    st.lists(st.sampled_from(ADDRESSES), min_size=1, max_size=3, unique=True),
    min_size=1,
    max_size=2,
).map(
    lambda lists: tuple(
        Machine(f"box-{index}", f"Box {index}", addresses=tuple(addresses))
        for index, addresses in enumerate(lists)
    )
)
# Each round: the addresses that answer, and which machine C is pressed on.
rounds = st.lists(
    st.tuples(st.frozensets(st.sampled_from(ADDRESSES)), st.integers(0, 1)),
    min_size=2,
    max_size=3,
)


@pytest.mark.asyncio
@settings(max_examples=4)
@given(machines=machine_lists, open_by_round=rounds)
async def test_connect_uses_the_last_finished_online_address(
    machines: tuple[Machine, ...], open_by_round: list[tuple[frozenset[str], int]]
) -> None:
    """For any direct machines and any sequence of rounds, each with its own
    set of open addresses: Connect while a round runs uses the address the
    last finished round found online (none before the first finishes), and
    after the last round the address that round found."""
    checker = HeldChecker()
    launcher = Mock(return_value=0)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "launch_ssh", launcher)
        patch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        patch.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
        patch.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
        app = SSHWorkbenchApp(machines, checker=checker)
        try:
            async with app.run_test() as pilot:
                finished: frozenset[str] | None = None

                async def connect(pick: int, when: str) -> None:
                    index = pick % len(machines)
                    app.query_one(ListView).index = index
                    await wait_for(
                        pilot, lambda: app.query_one(ListView).index == index
                    )
                    launcher.reset_mock()
                    app.action_connect()
                    await pilot.pause()
                    assert launcher.call_count == 1, when
                    assert launcher.call_args.args == expected_call(
                        machines[index], finished
                    ), when

                for number, (open_hosts, pick) in enumerate(open_by_round):
                    checker.open_hosts = open_hosts
                    if number:
                        checker.hold.clear()
                        await pilot.press("r")
                    await wait_for(
                        pilot,
                        lambda: states(app) == [State.CHECKING] * len(machines),
                    )
                    await connect(pick, f"during round {number + 1}")
                    checker.hold.set()
                    await wait_for(pilot, lambda: State.CHECKING not in states(app))
                    finished = open_hosts
                await connect(open_by_round[-1][1], "after the last round")
        finally:
            checker.hold.set()
