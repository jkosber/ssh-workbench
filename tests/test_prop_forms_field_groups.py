"""Property: the machine form shows every field of the chosen connection kind
whole, at any terminal size from 40x16, before and after a resize and a switch
to the other kind.

dd68934 fixed #alias-fields and #direct-fields defaulting to 1fr, which the
scrolling form squeezed to one row, so the fields after the first were cut off.
"""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.widgets import RadioButton

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

LAB = Machine("lab", "Lab", addresses=("192.0.2.61",))
GROUPS = {
    "alias": ("alias-fields", ("alias", "hosts")),
    "direct": ("direct-fields", ("addresses", "user", "port", "key", "export_alias")),
}

sizes = st.tuples(st.integers(40, 160), st.integers(16, 50))


def ssh_config(hosts: int) -> str:
    return "".join(
        f"Host host-{index}.example\n    HostName 192.0.2.{index + 1}\n"
        for index in range(hosts)
    )


def check_group(form: MachineForm, kind: str) -> None:
    group_id, fields = GROUPS[kind]
    group = form.query_one(f"#{group_id}")
    for field in fields:
        region = form.query_one(f"#form-{field}").region
        assert region.height > 0, (kind, field)
        assert group.region.contains_region(region), (kind, field, region, group.region)


@settings(max_examples=2)
@given(
    hosts=st.integers(0, 12),
    first=sizes,
    second=sizes,
    kinds=st.permutations(sorted(GROUPS)),
)
async def test_every_field_of_the_chosen_kind_shows_whole(
    hosts: int, first: tuple[int, int], second: tuple[int, int], kinds: list[str]
) -> None:
    """Open the form at one size with one kind, then resize and switch to the
    other kind; each time every field of the chosen kind is whole in its group."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as mp:
        root = Path(temp)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text(ssh_config(hosts), encoding="ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines((LAB,))
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp((LAB,), config_path=path, file_text=text)
        async with app.run_test(size=first) as pilot:
            await pilot.press("a")
            await wait_for(pilot, lambda: showing(app, MachineForm))
            form = app.screen
            for size, kind in zip((first, second), kinds, strict=True):
                await pilot.resize_terminal(*size)
                form.query_one(f"#kind-{kind}", RadioButton).value = True
                await pilot.pause()
                check_group(form, kind)
