"""Property: when a form save's export fails, for any cause, whether the save
adds a machine or edits one, the failure is shown after the save's message and
the Include question is never asked: the line would point at a file that
wasn't written. The save goes through the form's own save path (A's and E's
callbacks call _save_one); tests/test_exports_ui.py drives the form itself.
Headless app, fictional machines, temporary SSH folders."""

import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.exports import EXPORT_NAME, ExportError, format_exports
from ssh_workbench.forms import ConfirmInclude

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

LAB = Machine("lab", "Lab", addresses=("192.0.2.61",))
BOX = Machine("box", "Box", addresses=("192.0.2.60",), export_alias=True)
EXPORTED_LAB = Machine("lab", "Lab", addresses=("192.0.2.61",), export_alias=True)
OTHER = Machine("other", "Other", addresses=("192.0.2.70",), export_alias=True)
# A folder's permissions stop a write only on POSIX.
CAUSES = ["foreign", "injected", *(["unwritable"] if os.name == "posix" else [])]
messages = st.text(
    st.characters(codec="ascii", min_codepoint=32, max_codepoint=126),
    min_size=1,
    max_size=30,
).map(lambda text: text.strip() or "fictional failure")


def connection_status(app: SSHWorkbenchApp) -> str:
    # The browser's slot, even while a question is open over it.
    return app.screen_stack[0].query_one("#connection-status", ResultSlot).message


@settings(max_examples=2, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    cause=st.sampled_from(CAUSES),
    config=st.sampled_from([b"Host mine\n    HostName 192.0.2.10\n", b"", None]),
    adds=st.booleans(),
    data=st.data(),
)
async def test_a_failed_export_never_asks_for_the_include(
    cause: str, config: bytes | None, adds: bool, data: st.DataObject
) -> None:
    with tempfile.TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as mp:
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        if config is not None:
            (folder / "config").write_bytes(config)
        path = root / "machines.toml"
        text = format_machines((LAB,))
        path.write_text(text, encoding="utf-8")
        other = root / "other.toml"
        if cause == "foreign":
            generated = format_exports([OTHER], other)
            (folder / EXPORT_NAME).write_text(generated, encoding="utf-8")
            problem = (
                f"{EXPORT_NAME} holds the exports of {other}; this machine file's "
                "exports were not written."
            )
        elif cause == "injected":
            message = data.draw(messages, label="message")

            def refuse(folder: Path, machines: object, source: Path) -> None:
                raise ExportError(message)

            mp.setattr(app_module, "write_exports", refuse)
            problem = message
        else:
            problem = f"Could not write {EXPORT_NAME}: permission denied."
        app = SSHWorkbenchApp((LAB,), config_path=path, file_text=text)
        try:
            async with app.run_test() as pilot:
                await pilot.pause()
                if cause == "unwritable":
                    folder.chmod(0o500)
                if adds:
                    saved = app._save_one([*app.machines, BOX], len(app.machines))
                    expected = f"Saved machine 2: box. {problem}"
                else:
                    saved = app._save_one([EXPORTED_LAB], 0)
                    expected = f"Saved machine 1: lab. {problem}"
                assert saved is None
                await wait_for(
                    pilot,
                    lambda: (
                        isinstance(app.screen, ConfirmInclude)
                        or problem in connection_status(app)
                    ),
                )
                await pilot.pause()
                await pilot.pause()
                assert not isinstance(app.screen, ConfirmInclude)
                assert connection_status(app) == expected
        finally:
            folder.chmod(0o700)
        if config is None:
            assert not (folder / "config").exists()
        else:
            assert (folder / "config").read_bytes() == config
