"""K with an existing key on a Windows target: any key too large is refused first.

A key whose Windows install command is longer than cmd.exe accepts is refused
before the terminal is handed off, with nothing run and nothing written; a key
that fits is installed with its command. Each headless run takes about a
second, so the draws are few, from sizes on both sides of the limit (6416 bits
with no comment); test_prop_keys_windows_cmd_limit.py covers the limit itself.
No real ssh-keygen, SSH or key is used.
"""

import base64
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import OptionList, RadioButton

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import (
    KeySetupError,
    PublicKey,
    windows_install_command,
)

pytestmark = pytest.mark.usefixtures("no_external_actions", "no_app_connections")

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"
BOX = Machine("box", "Box", user="dev", addresses=("192.0.2.60",))
CMD_BUDGET = 8191 - len('"c:\\windows\\system32\\cmd.exe" /c ""')
TOO_LARGE = (
    "This key is too large for the Windows install command, which cmd.exe "
    "limits to 8191 characters. Use an Ed25519 key or an RSA key of up to "
    "4096 bits; nothing was installed."
)
WORKS = "Key login works. The key is saved as this machine's key. Machine 1: box"


def rsa_key(bits: int, comment: str | None) -> PublicKey:
    """An RSA public key of the given size in the OpenSSH layout; no private half."""
    parts = (b"ssh-rsa", b"\x01\x00\x01", b"\x00" + b"\xc1" * (bits // 8))
    data = b"".join(struct.pack(">I", len(part)) + part for part in parts)
    return PublicKey("ssh-rsa", base64.b64encode(data).decode(), comment)


def fits_cmd(key: PublicKey) -> bool:
    """Whether the key's Windows command is within what cmd.exe accepts."""
    try:
        return len(windows_install_command(key)) <= CMD_BUDGET
    except KeySetupError:
        return False


class Native:
    """Records each handed-off command and exits with 0."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        return 0


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


def option_labels(screen: KeySetup) -> list[str]:
    options = screen.query_one(OptionList)
    return [
        str(options.get_option_at_index(index).prompt)
        for index in range(options.option_count)
    ]


@settings(max_examples=2, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    # The first value, which Hypothesis draws first, is past the limit.
    bits=st.sampled_from([8192, 6000, 6416, 6424, 16384]),
    comment=st.sampled_from([None, "big", "dev@workstation", "c" * 100]),
)
@pytest.mark.asyncio
async def test_a_windows_key_is_handed_off_only_with_a_command_cmd_accepts(
    bits: int, comment: str | None
) -> None:
    key = rsa_key(bits, comment)
    native = Native()
    suspended: list[bool] = []
    with tempfile.TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as mp:
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="ascii")
        (folder / "id_key.pub").write_text(key.line + "\n", "ascii")
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        path = root / "machines.toml"
        text = format_machines((BOX,))
        path.write_text(text, encoding="utf-8")
        mp.setattr(app_module, "run_native", native)
        mp.setattr(app_module, "find_ssh", lambda: SSH)
        mp.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        mp.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
        mp.setattr(
            HeadlessDriver,
            "suspend_application_mode",
            lambda self: suspended.append(True),
        )
        mp.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
        app = SSHWorkbenchApp((BOX,), config_path=path, file_text=text)
        async with app.run_test() as pilot:
            await pilot.press("k")
            await wait_for(
                pilot,
                lambda: isinstance(app.screen, KeySetup) and app.screen.is_mounted,
            )
            screen = app.screen
            assert option_labels(screen)[0].endswith("id_key.pub")
            screen.query_one("#system-windows", RadioButton).value = True
            await pilot.pause()
            await pilot.press("enter")
            await wait_for(pilot, lambda: "Machine 1:" in connection_status(app))
            status = connection_status(app)
        if not fits_cmd(key):
            assert status == f"{TOO_LARGE} Machine 1: box"
            assert native.calls == []
            assert suspended == []
            assert path.read_text(encoding="utf-8") == text
        else:
            assert status == WORKS
            assert suspended
            assert native.calls[0][-1] == windows_install_command(key)
            assert len(native.calls) == 2
