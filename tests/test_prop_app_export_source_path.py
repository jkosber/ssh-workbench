"""Exported aliases: the generated file names its machine file by an absolute path.

A relative --config path, written into the generated file's header, would
name a different file for anyone reading it from another folder. For any
relative path to the machine file (down into folders, up with `..`, through
`.`), any machines with at least one exported, and a save of any of them,
the header names the machine file's absolute path, and that path is the
machine file. Everything is fictional and in temporary folders: no real SSH
config, SSH folder or machine file.
"""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets import ListView

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.exports import EXPORT_NAME, format_exports
from ssh_workbench.forms import MachineForm

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

USER_CONFIG = b"Host mine\n    HostName 192.0.2.10\n"
SOURCE = "# Machine file: "
# The working folder, two levels down so that `..` stays inside the
# temporary folder.
WORKING = ("work", "here")


def result_text(app: SSHWorkbenchApp) -> str:
    """The save result without its glyph."""
    slot = app.query_one("#connection-status")
    message = getattr(slot, "message", None)
    return message if isinstance(message, str) else str(slot.content)


# push_screen makes a screen current before it has composed its widgets.
def showing(app: SSHWorkbenchApp, kind: type) -> bool:
    return isinstance(app.screen, kind) and app.screen.is_mounted


machines = st.lists(
    st.tuples(st.sampled_from(["box", "lab", "web"]), st.booleans()),
    min_size=1,
    max_size=3,
    unique_by=lambda pair: pair[0],
).map(
    lambda pairs: tuple(
        Machine(
            name,
            name.title(),
            addresses=(f"192.0.2.{60 + index}",),
            # The first is exported, so the file is always written.
            export_alias=exported or index == 0,
        )
        for index, (name, exported) in enumerate(pairs)
    )
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    ups=st.integers(0, len(WORKING)),
    downs=st.lists(st.sampled_from(["data", "my files", ".", "x.d"]), max_size=2),
    name=st.sampled_from(["machines.toml", "fleet list.toml"]),
    listed=machines,
    pick=st.integers(0, 2),
)
async def test_the_generated_file_names_a_relative_machine_file_absolutely(
    ups: int,
    downs: list[str],
    name: str,
    listed: tuple[Machine, ...],
    pick: int,
) -> None:
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as monkeypatch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_bytes(USER_CONFIG)
        monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        working = root.joinpath(*WORKING)
        working.mkdir(parents=True)
        monkeypatch.chdir(working)
        # As typed after --config: relative to the working folder.
        relative = Path(*([".."] * ups), *downs, name)
        assert not relative.is_absolute()
        relative.parent.mkdir(parents=True, exist_ok=True)
        text = format_machines(listed)
        relative.write_text(text, encoding="utf-8")
        index = min(pick, len(listed) - 1)
        machine = listed[index]
        app = SSHWorkbenchApp(listed, config_path=relative, file_text=text)
        async with app.run_test() as pilot:
            machine_list = app.query_one("#machine-list", ListView)
            await wait_for(pilot, lambda: machine_list.index == 0)
            for row in range(1, index + 1):
                await pilot.press("down")
                await wait_for(pilot, lambda row=row: machine_list.index == row)
            await pilot.press("e")
            await wait_for(pilot, lambda: showing(app, MachineForm))
            await pilot.press("ctrl+s")
            saved = f"Saved machine {index + 1}: {machine.id}."
            await wait_for(pilot, lambda: saved in result_text(app))
        generated = (folder / EXPORT_NAME).read_text(encoding="utf-8")
        (source,) = [
            line.removeprefix(SOURCE)
            for line in generated.splitlines()
            if line.startswith(SOURCE)
        ]
        # The header's path is absolute and is the machine file itself.
        assert Path(source).is_absolute()
        assert Path(source).samefile(working / relative)
        assert generated == format_exports(listed, working / relative)
