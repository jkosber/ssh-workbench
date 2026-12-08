"""Property: from 60 columns up, the export checkbox shows its whole label on
its one row, inside the direct fields and the form, at any height and after a
resize.

dd68934 also shortened the checkbox's label: a checkbox label does not wrap,
and "Export as an SSH alias: ssh <ID> works in any terminal" ran past the form's
right edge below about 80 columns.
"""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import Checkbox, RadioButton

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

LAB = Machine("lab", "Lab", addresses=("192.0.2.61",))

sizes = st.tuples(st.integers(60, 160), st.integers(16, 50))


def check_label(form: MachineForm) -> None:
    box = form.query_one("#form-export_alias", Checkbox)
    label = str(box.label)
    row = "".join(segment.text for segment in box.render_line(0))
    assert label in row and "\u2026" not in row, (label, row)
    region = box.region
    for outer in (form.query_one("#direct-fields"), form.query_one("#machine-form")):
        inside = outer.region
        assert inside.x <= region.x and region.right <= inside.right, (
            outer.id,
            region,
            inside,
        )


@settings(max_examples=2)
@given(first=sizes, second=sizes)
async def test_the_export_label_shows_whole_from_60_columns(
    first: tuple[int, int], second: tuple[int, int]
) -> None:
    """Choose a direct connection at one size, then resize: each time the label
    is drawn whole and the checkbox stays inside its group and the form."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines((LAB,))
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp((LAB,), config_path=path, file_text=text)
        async with app.run_test(size=first) as pilot:
            await pilot.press("a")
            await wait_for(pilot, lambda: showing(app, MachineForm))
            form = app.screen
            form.query_one("#kind-direct", RadioButton).value = True
            await pilot.pause()
            check_label(form)
            await pilot.resize_terminal(*second)
            await pilot.pause()
            check_label(form)
