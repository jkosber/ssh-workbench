"""A link name with a line break does not load.

The form's links box holds one link per line. Textual's TextArea splits the
text it is given where str.splitlines does, and the form splits the box's text
the same way when it saves, so a name with one of those characters could not
come back from an unchanged edit as it was. Outer spaces still load; the form
drops them when it saves. Fictional machines only.
"""

import sys

import pytest
from support import wait_for
from textual.app import App

from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    parse_machines,
)
from ssh_workbench.forms import MachineForm

pytestmark = pytest.mark.usefixtures("no_external_actions")

URL = "https://docs.example/"
# Every character at which str.splitlines ends a line.
LINE_BREAKS = "\n\x0b\x0c\r\x1c\x1d\x1e\x85\u2028\u2029"


def lab(name: str) -> Machine:
    return Machine("lab", "Lab", alias="lab-host", links=(Link(name, URL),))


class Host(App[None]):
    pass


async def saved_by_form(machine: Machine) -> list[Machine]:
    """Open the form on `machine`, press Ctrl+S without changing anything and
    return what it handed over to save."""
    saved: list[Machine] = []
    app = Host()
    async with app.run_test(size=(80, 24)) as pilot:
        form = MachineForm(machine, frozenset, (), saved.append, lambda: None)
        app.push_screen(form)
        await wait_for(pilot, lambda: app.screen is form and form.is_mounted)
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: bool(saved))
    return saved


def test_the_line_breaks_are_the_ones_str_splitlines_ends_a_line_at() -> None:
    found = [
        character
        for character in map(chr, range(sys.maxunicode + 1))
        if len(f"a{character}b".splitlines()) != 1
    ]
    assert "".join(found) == LINE_BREAKS


@pytest.mark.parametrize(
    "name",
    ["0\r", *(f"Docs{character}v2" for character in LINE_BREAKS)],
    ids=repr,
)
def test_a_link_name_with_a_line_break_does_not_load(name: str) -> None:
    with pytest.raises(ConfigError) as error:
        parse_machines(format_machines([lab(name)]))
    assert str(error.value) == (
        "machines[1].links[1].name: expected one line, without line breaks"
    )


@pytest.mark.asyncio
async def test_outer_spaces_of_a_link_name_load_and_the_form_drops_them() -> None:
    machine = lab(" Docs")
    assert parse_machines(format_machines([machine])) == [machine]
    assert await saved_by_form(machine) == [lab("Docs")]
