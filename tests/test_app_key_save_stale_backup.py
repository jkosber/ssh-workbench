"""K's save while the backup cannot be replaced: the note follows a full stop.

K's result ends with the machine's position and ID and no full stop. When the
save that stores the new key cannot replace machines.toml.bak, the backup note
comes after it, so the ID gets a full stop first. No real ssh-keygen, SSH or
key is used: the handed-off steps are replaced, and the fictional key files
are written in tmp_path.
"""

import base64
import struct
from pathlib import Path

import pytest
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, read_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
NOTE = "The backup machines.toml.bak could not be replaced; it holds an older copy."
NEW_KEY = PublicKey(
    "ssh-ed25519",
    base64.b64encode(
        struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + b"\x09" * 32
    ).decode(),
    "ssh-workbench-box",
)


def handed_off(arguments: list[str], name: str = "SSH") -> int:
    """Every handed-off step succeeds; ssh-keygen writes a fictional key pair."""
    if arguments[0] == KEYGEN:
        private = Path(arguments[arguments.index("-f") + 1])
        private.write_text("fictional private half\n", encoding="ascii")
        Path(f"{private}.pub").write_text(NEW_KEY.line + "\n", encoding="ascii")
    return 0


def status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


async def test_a_key_save_ends_its_result_with_a_full_stop_before_the_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    (folder / "config").write_text("", encoding="ascii")
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    path = tmp_path / "machines.toml"
    text = format_machines((BOX,))
    path.write_text(text, encoding="utf-8")
    backup = tmp_path / "machines.toml.bak"
    backup.mkdir()
    (backup / "kept.txt").write_text("older copy\n", encoding="utf-8")
    monkeypatch.setattr(app_module, "run_native", handed_off)
    monkeypatch.setattr(app_module, "find_ssh", lambda: SSH)
    monkeypatch.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
    monkeypatch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
    monkeypatch.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
    monkeypatch.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
    app = SSHWorkbenchApp((BOX,), config_path=path, file_text=text)
    async with app.run_test() as pilot:
        await pilot.press("k")
        await wait_for(pilot, lambda: showing(app, KeySetup))
        # The folder has no public key, so the one option creates a key.
        await pilot.press("enter")
        await wait_for(
            pilot,
            lambda: (
                len(app.screen_stack) == 1
                and not app._rebuilding
                and NOTE in status(app)
            ),
        )
        assert status(app) == (
            "Key login works. The key is saved as this machine's key. "
            f"Machine 1: box. {NOTE}"
        )
    saved, _ = read_machines(path)
    assert [machine.key for machine in saved] == [str(folder / "id_ed25519_box")]
    assert [item.name for item in backup.iterdir()] == ["kept.txt"]
