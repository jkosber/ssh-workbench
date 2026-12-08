"""Any string of digits in the form's port field gives a port error or none;
the form never crashes on it.

Regression class for 82b586f: the form turned any all-digit port into an int,
and Python refuses to convert more than 4300 digits, so a long digit string
crashed the app. For any digit string, whatever its length or leading zeros,
the app keeps running and the port error is empty or "expected an integer from
1 to 65535"; it is empty for a port of 1 to 65535 written in at most five
digits, and it is never empty for a number outside that range.
"""

import asyncio
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textual.widgets import Input, RadioButton, Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]


# Keys go in with App.simulate_key and each step waits on its condition.
# pilot.press and pilot.pause() wait for an idle CPU after every event, which
# on a busy machine costs a third of a second a call.
async def wait_for(pilot, predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await pilot.pause(0.005)


def showing(app, kind) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


def machine(identifier: str) -> Machine:
    return Machine(identifier, identifier.title(), alias=f"{identifier}-host")


async def open_add_form(app: SSHWorkbenchApp, pilot) -> MachineForm:
    # Actions stay off until the list is ready; a key before then does nothing.
    await wait_for(pilot, lambda: app.check_action("add", ()) is True)
    app.simulate_key("a")
    await wait_for(pilot, lambda: showing(app, MachineForm))
    return app.screen


MESSAGE = "expected an integer from 1 to 65535"
PENDING = "not checked yet"
# Short runs and runs of thousands of digits, which Hypothesis seldom draws by
# itself; Python refuses to convert more than 4300 digits to an int.
DIGITS = st.tuples(
    st.text("0123456789", min_size=1, max_size=6),
    st.sampled_from("0123456789"),
    st.one_of(st.integers(0, 8), st.integers(4000, 8000)),
).map(lambda parts: parts[0] + parts[1] * parts[2])


@settings(max_examples=2)
@given(ports=st.lists(DIGITS, min_size=1, max_size=4, unique=True))
async def test_any_digit_port_is_checked_without_a_crash(ports: list[str]) -> None:
    text = format_machines([machine("garden")])
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "machines.toml"
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            form = await open_add_form(app, pilot)
            form.query_one("#kind-direct", RadioButton).value = True
            for field, value in (
                ("id", "big"),
                ("name", "Big"),
                ("addresses", "big.example"),
            ):
                form.query_one(f"#form-{field}", Input).value = value
            # Let those changes be checked before the port's own check is awaited.
            await pilot.pause()
            for port in ports:
                label = form.query_one("#form-port-error", Static)
                # The form rewrites every error row when it checks a change.
                label.update(PENDING)
                form.query_one("#form-port", Input).value = port
                await wait_for(
                    pilot, lambda: not app.is_running or str(label.content) != PENDING
                )
                assert app.is_running
                error = str(label.content)
                assert error in ("", MESSAGE)
                # Six significant digits or more is over 65535 whatever they are.
                significant = port.lstrip("0")
                number = int(significant or "0") if len(significant) <= 5 else None
                if number is None or not 1 <= number <= 65535:
                    assert error == MESSAGE
                elif len(port) <= 5:
                    assert error == ""
