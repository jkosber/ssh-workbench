"""Without a machine file location, add, edit and delete never open a screen.

An app given machines but no file (as from a caller that passes a list) has
nowhere to save, so A, E and X stay dimmed, their keys do nothing and calling
the edit or delete action directly opens no form or question, whatever the
machines, the selection or the keys pressed.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets import ListView

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Link, Machine

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

IDS = st.from_regex(r"[a-z][a-z0-9-]{0,8}", fullmatch=True)
NAMES = st.from_regex(r"[A-Za-z][A-Za-z0-9 ]{0,10}", fullmatch=True)


@st.composite
def machine(draw, machine_id: str) -> Machine:
    name = draw(NAMES)
    links = (
        (Link("Docs", f"https://example.com/{machine_id}"),)
        if draw(st.booleans())
        else ()
    )
    if draw(st.booleans()):
        return Machine(machine_id, name, alias=f"{machine_id}-host", links=links)
    key = draw(st.sampled_from([None, "~/.ssh/id_ed25519_example"]))
    return Machine(
        machine_id,
        name,
        user=draw(st.sampled_from([None, "example"])),
        addresses=(f"192.0.2.{draw(st.integers(1, 254))}",),
        key=key,
        links=links,
    )


MACHINE_LISTS = st.lists(IDS, min_size=1, max_size=4, unique=True).flatmap(
    lambda ids: st.tuples(*(machine(machine_id) for machine_id in ids))
)
# The keys of the three file actions, in either case, and moves between rows.
KEYS = st.lists(
    st.sampled_from(["a", "e", "x", "A", "E", "X", "up", "down", "home", "end"]),
    max_size=6,
)


def file_actions_dimmed(app: SSHWorkbenchApp) -> bool:
    return all(
        app.check_action(action, ()) is None for action in ("add", "edit", "delete")
    )


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=1 if GATE else settings.default.max_examples)
@given(machines=MACHINE_LISTS, start=st.integers(0, 3), keys=KEYS)
async def test_without_a_file_location_add_edit_and_delete_never_open(
    machines: tuple[Machine, ...], start: int, keys: list[str]
) -> None:
    app = SSHWorkbenchApp(machines)
    async with app.run_test() as pilot:
        machine_list = app.query_one("#machine-list", ListView)
        index = start % len(machines)
        machine_list.index = index
        await wait_for(pilot, lambda: machine_list.index == index)
        # Every way the property can break, gathered for one assertion.
        problems: list[tuple[str, str]] = []
        for key in [*keys, "end of keys"]:
            if not file_actions_dimmed(app):
                problems.append(("offered", key))
            if key == "end of keys":
                break
            await pilot.press(key)
            if len(app.screen_stack) != 1:
                problems.append(("opened", key))
                break
        # The actions themselves refuse too, as a command or a stale binding
        # could call them. One at a time: a second screen pushed before the
        # first has mounted breaks the first.
        for action in (app.action_edit, app.action_delete):
            if len(app.screen_stack) != 1:
                break
            action()
            if len(app.screen_stack) != 1:
                problems.append(("opened", action.__name__))
        if app.machines != machines:
            problems.append(("changed", "machines"))
        assert problems == []
