"""A new selection resets the details scroll in the same call that handles it.

The details pane of a long machine can be scrolled anywhere. Whichever
machine the list moves to next, and wherever the pane was, handling the
highlight leaves the pane at the top before any later screen refresh, so no
frame shows the new machine still scrolled down.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.containers import VerticalScroll
from textual.widgets import ListView, Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Link, Machine

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


def long_machine(number: int, repeats: tuple[int, ...]) -> Machine:
    """A machine whose links are long enough to scroll the details pane at
    every size drawn below."""
    return Machine(
        f"long-demo-{number}",
        f"Long demo {number}",
        alias=f"long-demo-{number}-host",
        links=tuple(
            Link(f"Docs {part}", "https://example.com/" + "docs/" * count)
            for part, count in enumerate(repeats)
        ),
    )


machine_links = st.lists(st.integers(120, 200), min_size=2, max_size=3).map(tuple)
# A move: how many rows further down the list (wrapping) the next machine is,
# and how far down, as a share of the pane's scroll range, the pane is first.
moves = st.lists(
    st.tuples(st.integers(1, 3), st.floats(0.01, 1.0)), min_size=1, max_size=4
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(
    links=st.lists(machine_links, min_size=2, max_size=4),
    size=st.sampled_from([(80, 24), (60, 20), (100, 30)]),
    moves=moves,
)
async def test_any_new_selection_resets_the_scroll_before_the_next_frame(
    links: list[tuple[int, ...]],
    size: tuple[int, int],
    moves: list[tuple[int, float]],
) -> None:
    machines = [long_machine(number, repeats) for number, repeats in enumerate(links)]
    app = SSHWorkbenchApp(machines)
    async with app.run_test(size=size) as pilot:
        pane = app.query_one("#machine-details", VerticalScroll)
        machine_list = app.query_one(ListView)
        await wait_for(pilot, lambda: pane.max_scroll_y > 0)
        current = 0
        for step, share in moves:
            target = (current + step) % len(machines)
            if target == current:
                target = (current + 1) % len(machines)
            pane.scroll_to(
                y=max(1, round(share * pane.max_scroll_y)),
                animate=False,
                immediate=True,
            )
            assert pane.scroll_y > 0
            machine_list.index = target
            # Called directly, not through a key press, so nothing is awaited
            # and no screen refresh can run before the asserts.
            app.on_list_view_highlighted(
                ListView.Highlighted(machine_list, machine_list.highlighted_child)
            )
            assert pane.scroll_y == 0
            assert str(app.query_one("#details-name", Static).content) == (
                machines[target].name
            )
            current = target
            # The new machine is laid out before the next move scrolls it.
            await wait_for(
                pilot,
                lambda: machine_list.index == target and pane.max_scroll_y > 0,
            )
