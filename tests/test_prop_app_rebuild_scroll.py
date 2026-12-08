"""A save that rebuilds the machine list keeps the selected row on screen.

For any number of machines, any terminal size, any selected row, and a delete
or an edit that rebuilds the list, the rebuilt list's highlighted row lies
wholly inside the list's visible region once the screen has laid it out. The
rebuilt list scrolled to its index before it had a size, so a row below the
first screenful stayed hidden. Fictional machines and a temporary machine file
only.
"""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import footer_ready, showing, wait_for
from textual.widgets import Input, ListView

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, MachineForm


def machines(count: int) -> tuple[Machine, ...]:
    return tuple(
        Machine(
            f"demo-{number:02d}",
            f"Demo {number:02d}",
            addresses=(f"192.0.2.{number + 10}",),
        )
        for number in range(count)
    )


def rows_on_screen(machine_list: ListView) -> list[int]:
    """The rows whose whole region lies inside the list's visible region."""
    visible = machine_list.scrollable_content_region
    return [
        index
        for index, row in enumerate(machine_list.children)
        if visible.contains_region(row.region)
    ]


def rebuilt(app: SSHWorkbenchApp, old_list: ListView) -> bool:
    """The rebuild replaced the list, gave the new one focus, and laid it out."""
    lists = app.query("#machine-list")
    if len(lists) != 1 or lists.first() is old_list:
        return False
    new_list = lists.first(ListView)
    return (
        app.focused is new_list
        and new_list.highlighted_child is not None
        and new_list.scrollable_content_region.height > 0
        and new_list.highlighted_child.region.height > 0
    )


@st.composite
def cases(draw: st.DrawFn) -> tuple[int, int, tuple[int, int], str]:
    # Drawn so that the simplest case is the hardest one: the longest list,
    # its last row selected, in the smallest terminal.
    count = 20 - draw(st.integers(0, 18))
    selected = count - 1 - draw(st.integers(0, count - 1))
    size = (draw(st.integers(60, 140)), draw(st.integers(12, 40)))
    return count, selected, size, draw(st.sampled_from(["delete", "edit"]))


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(cases())
async def test_a_rebuilt_list_shows_its_highlighted_row(
    case: tuple[int, int, tuple[int, int], str],
) -> None:
    count, selected, size, action = case
    listed = machines(count)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "machines.toml"
        text = format_machines(listed)
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        async with app.run_test(size=size) as pilot:
            old_list = app.query_one("#machine-list", ListView)
            # A list scrolls to a new index only once it has its final size.
            await wait_for(pilot, lambda: app.focused is old_list and footer_ready(app))
            old_list.index = selected
            await wait_for(
                pilot,
                lambda: (
                    old_list.highlighted_child is old_list.children[selected]
                    and selected in rows_on_screen(old_list)
                ),
            )
            if action == "delete":
                await pilot.press("x")
                await wait_for(pilot, lambda: showing(app, ConfirmDelete))
                await pilot.press("y")
                expected = min(selected, count - 2)
            else:
                await pilot.press("e")
                await wait_for(pilot, lambda: showing(app, MachineForm))
                app.screen.query_one("#form-name", Input).value = "Renamed demo"
                await pilot.press("ctrl+s")
                expected = selected
            await wait_for(pilot, lambda: rebuilt(app, old_list))
            # The scroll runs after the refresh that lays the new list out.
            await pilot.pause()
            await pilot.pause()
            machine_list = app.query_one("#machine-list", ListView)
            assert machine_list.index == expected
            assert machine_list.highlighted_child is machine_list.children[expected]
            assert expected in rows_on_screen(machine_list), (
                expected,
                machine_list.scroll_y,
                rows_on_screen(machine_list),
            )
