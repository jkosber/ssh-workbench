"""Property: while a saved or reloaded list is rebuilt, no action is on.

Between a save (or a reload after an outside change) and the end of the panes'
rebuild, the app already holds the new machines while the old list is still
mounted, with its old selection. Before bd30fe8 the actions read that old
selection against the new machines: after a delete or a reload an action could
reach another machine, and after deleting the last row it raised IndexError.
"""

import dataclasses
import tempfile
import traceback
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets import ListView

from ssh_workbench.app import MachinePanes, SSHWorkbenchApp
from ssh_workbench.config import Link, Machine, format_machines, parse_machines
from ssh_workbench.forms import ConfirmDelete

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

# Every key the browser binds, but quitting, which is always on.
ACTIONS = tuple(
    dict.fromkeys(
        binding.action
        for binding in SSHWorkbenchApp.BINDINGS
        if binding.action != "quit"
    )
)


def machine(position: int, alias: bool, linked: bool) -> Machine:
    name = f"Machine {position}"
    links = (Link("Docs", f"https://example.com/m{position}"),) if linked else ()
    if alias:
        return Machine(f"m{position}", name, alias=f"m{position}-host", links=links)
    address = f"192.0.2.{position + 10}"
    return Machine(f"m{position}", name, addresses=(address,), links=links)


MACHINES = st.lists(
    st.tuples(st.booleans(), st.booleans()), min_size=1, max_size=4
).map(lambda kinds: tuple(machine(n, *kind) for n, kind in enumerate(kinds)))


def showing(app: SSHWorkbenchApp, kind: type) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def observe(app: SSHWorkbenchApp) -> dict[str, object]:
    """What each action says now; an error is recorded as its answer."""
    answers: dict[str, object] = {}
    for action in ACTIONS:
        try:
            answers[action] = app.check_action(action, ())
        except Exception as error:  # noqa: BLE001 - the error is the answer
            answers[action] = repr(error)
    return answers


async def press(app: SSHWorkbenchApp, pilot, key: str, until) -> None:
    """One key, then wait until it has done what it should."""
    app.simulate_key(key)
    await wait_for(pilot, until)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(machines=MACHINES, data=st.data(), outside=st.booleans())
async def test_no_action_is_on_while_the_list_is_rebuilt(
    machines: tuple[Machine, ...], data: st.DataObject, outside: bool
) -> None:
    """Delete any machine, or try to after another program rewrote the file
    (the delete then reloads the file instead): when the panes start to
    rebuild, no binding but quit is on and none raises, and the app runs on.
    Afterwards the actions are back, on the machine the operation selects."""
    selected = data.draw(st.integers(0, len(machines) - 1), label="selected")
    chosen = machines[selected]
    if outside:
        expected = chosen.id
    else:
        remaining = [m.id for m in machines if m.id != chosen.id]
        expected = remaining[min(selected, len(remaining) - 1)] if remaining else None
    original = MachinePanes.recompose
    during: list[dict[str, object]] = []
    rebuilt: list[bool] = []
    after: dict[str, object] = {}

    async def observed_recompose(self: MachinePanes) -> None:
        # The old list is still mounted; the app already holds the new machines.
        during.append(observe(self.app))
        await original(self)
        rebuilt.append(True)

    # Each example patches and makes its own folder; fixtures are shared.
    with (
        pytest.MonkeyPatch.context() as patch,
        tempfile.TemporaryDirectory() as folder,
    ):
        patch.setattr(MachinePanes, "recompose", observed_recompose)
        path = Path(folder) / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        # A crash of the app is an outcome to check, not the end of the example.
        crash: Exception | None = None
        try:
            async with app.run_test(size=(100, 30)) as pilot:
                machine_list = app.query_one("#machine-list", ListView)
                machine_list.index = selected
                await wait_for(pilot, lambda: machine_list.index == selected)
                await press(app, pilot, "x", lambda: showing(app, ConfirmDelete))
                if outside:
                    # Another program renames every machine and reverses them.
                    changed = [
                        dataclasses.replace(m, name=f"{m.name} (outside)")
                        for m in reversed(machines)
                    ]
                    path.write_text(format_machines(changed), encoding="utf-8")
                await press(app, pilot, "y", lambda: bool(rebuilt))
                await pilot.pause()
                if app.machines:
                    new_list = app.query_one("#machine-list", ListView)
                    after["edit"] = app.check_action("edit", ())
                    after["selected"] = app.machines[new_list.index].id
        except Exception as error:  # noqa: BLE001 - checked below
            crash = error
    # Every action was off when the panes began to rebuild, and the app ran on.
    problems = {
        action: answer
        for action, answer in (during[0] if during else {}).items()
        if answer is not None and answer is not False
    }
    if crash is not None:
        problems["the app"] = "".join(traceback.format_exception(crash))
    assert problems == {}
    assert during, "the panes were never rebuilt"
    if expected is not None:
        assert after == {"edit": True, "selected": expected}
