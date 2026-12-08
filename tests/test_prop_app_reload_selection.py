"""A save or delete refused after an outside change keeps the same machine
selected, not the same row, and names the action to repeat.

Regression class for 82b586f, two bugs. Whatever the outside change did to the
list (reorder, insert, remove), the reload selects the machine that was
selected before when it is still listed and the first machine when it is not,
whether a form or the delete question was open. And whether the changed file
loads or is broken, the message says to repeat the action that was refused:
delete after a delete, save after a save from the form.
"""

import asyncio
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.widgets import Input, ListView

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete, MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

POOL = ("garden", "studio", "lab", "mint", "dock", "first")


def machine(identifier: str) -> Machine:
    return Machine(identifier, identifier.title(), alias=f"{identifier}-host")


# Keys go in with App.simulate_key and each step waits on its condition.
# pilot.press and pilot.pause() wait for an idle CPU after every event, which
# on a busy machine costs a third of a second a call.
async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause(0.005)


def showing(app, kind) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status").message


def selected_id(app: SSHWorkbenchApp) -> str | None:
    index = app.query_one(ListView).index
    return app.machines[index].id if index is not None else None


def outside_text(before, after, broken: bool) -> str:
    text = format_machines([machine(m) for m in before])
    outside = (
        "machines = [\n" if broken else format_machines([machine(m) for m in after])
    )
    # The same bytes are not an outside change.
    return "# touched elsewhere\n" + text if outside == text else outside


async def refused(
    before, index: int, outside: str, flow: str, folder: str, pilot, app
) -> str:
    """Select a machine, start the action, change the file, finish the action;
    return the refusal shown, with the browser on top again."""
    path = Path(folder) / "machines.toml"
    machine_list = app.query_one(ListView)
    machine_list.index = index
    await wait_for(pilot, lambda: machine_list.index == index)
    # Actions stay off until the list is ready; a key before then does nothing.
    await wait_for(pilot, lambda: app.check_action(flow, ()) is True)
    if flow == "delete":
        app.simulate_key("x")
        await wait_for(pilot, lambda: showing(app, ConfirmDelete))
        path.write_text(outside, encoding="utf-8")
        app.simulate_key("y")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        shown = status(app)
    else:
        app.simulate_key("a" if flow == "add" else "e")
        await wait_for(pilot, lambda: showing(app, MachineForm))
        form = app.screen
        form.query_one("#form-id", Input).value = (
            "web" if flow == "add" else before[index]
        )
        form.query_one("#form-name", Input).value = "Web"
        form.query_one("#form-alias", Input).value = "web-host"
        path.write_text(outside, encoding="utf-8")
        app.simulate_key("ctrl+s")
        message = form.query_one("#form-message")
        await wait_for(pilot, lambda: "outside Workbench" in str(message.content))
        shown = str(message.content)
        app.simulate_key("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
    assert path.read_text(encoding="utf-8") == outside
    return shown


def started(before, folder: str) -> SSHWorkbenchApp:
    text = format_machines([machine(m) for m in before])
    path = Path(folder) / "machines.toml"
    path.write_text(text, encoding="utf-8")
    return SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)


@st.composite
def scenarios(draw, flows, broken):
    before = draw(st.lists(st.sampled_from(POOL), min_size=1, max_size=5, unique=True))
    index = draw(st.integers(0, len(before) - 1))
    after = draw(st.lists(st.sampled_from(POOL), max_size=6, unique=True))
    return before, index, after, draw(broken), draw(st.sampled_from(flows))


@settings(max_examples=3)
@given(
    scenario=scenarios(
        flows=("add", "edit", "delete"),
        broken=st.just(False),
    )
)
async def test_reload_selects_the_same_machine_not_the_same_row(scenario) -> None:
    before, index, after, _, flow = scenario
    with tempfile.TemporaryDirectory() as folder:
        app = started(before, folder)
        async with app.run_test() as pilot:
            outside = outside_text(before, after, broken=False)
            await refused(before, index, outside, flow, folder, pilot, app)
            if not after:
                # An empty file shows the empty state, which has no list.
                return
            # The rebuild replaces the list, so it is looked up each time.
            await wait_for(
                pilot,
                lambda: (
                    not app._rebuilding
                    and len(lists := app.query(ListView)) == 1
                    and len(lists.first().children) == len(after)
                ),
            )
            assert [m.id for m in app.machines] == after
            chosen = before[index]
            assert selected_id(app) == (chosen if chosen in after else after[0])


@settings(max_examples=2)
@given(scenario=scenarios(flows=("add", "delete"), broken=st.booleans()))
async def test_refusal_names_the_action_to_repeat(scenario) -> None:
    before, index, after, broken, flow = scenario
    with tempfile.TemporaryDirectory() as folder:
        app = started(before, folder)
        async with app.run_test() as pilot:
            outside = outside_text(before, after, broken)
            shown = await refused(before, index, outside, flow, folder, pilot, app)
            verb = "delete" if flow == "delete" else "save"
            assert shown.endswith(f"then {verb} again.")
