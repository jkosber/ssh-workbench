"""Properties: no PowerShell progress record reaches the terminal (8be1fc4).

Without a console, Windows PowerShell sends a progress record to redirected
output as CLIXML; Set-Acl wrote "Preparing modules for first use." that way
whenever the module cache was rebuilt. For any fictional key, any existing
key file and any set of the script's cmdlets that write a progress record,
the Windows install prints only its one status line and nothing else.

PowerShell on Linux cannot rebuild the Windows module cache, so a cmdlet that
writes progress is stood in for by a function of the same name that writes a
progress record and then calls the real cmdlet. The scripts run only against
temporary folders.
"""

import base64
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.keys import KEY_TYPES, PublicKey, windows_install_command

INSTALLED = "SSH Workbench: key installed.\n"
ALREADY = "SSH Workbench: the key was already installed.\n"
SAFE = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._@+-"
WINDOWS_PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "
# The cmdlets of the standard-user branch, by the module that owns each one;
# the first three run on every path.
CMDLETS = {
    "Join-Path": "Microsoft.PowerShell.Management",
    "New-Item": "Microsoft.PowerShell.Management",
    "Test-Path": "Microsoft.PowerShell.Management",
    "Get-Item": "Microsoft.PowerShell.Management",
    "Get-Content": "Microsoft.PowerShell.Management",
    "Select-String": "Microsoft.PowerShell.Utility",
}


def make_blob(key_type: str, payload: bytes) -> str:
    """Base64 in the OpenSSH layout: a length-prefixed type, then key data."""
    data = (
        struct.pack(">I", len(key_type))
        + key_type.encode()
        + struct.pack(">I", len(payload))
        + payload
    )
    return base64.b64encode(data).decode()


@st.composite
def public_keys(draw: st.DrawFn) -> PublicKey:
    key_type = draw(st.sampled_from(sorted(KEY_TYPES)))
    payload = draw(st.binary(min_size=1, max_size=48))
    comment = draw(st.none() | st.text(st.sampled_from(SAFE), min_size=1, max_size=12))
    return PublicKey(key_type, make_blob(key_type, payload), comment)


def noisy(name: str) -> str:
    """A function that shadows a cmdlet: one progress record, then the cmdlet."""
    cmdlet = f"{CMDLETS[name]}\\{name}"
    return (
        f"function {name} {{\n"
        "  Write-Progress -Activity 'Preparing modules for first use.'"
        " -Status ' ' -PercentComplete 0\n"
        f"  if ($MyInvocation.ExpectingInput) {{ $input | {cmdlet} @args }}\n"
        f"  else {{ {cmdlet} @args }}\n"
        "}\n"
    )


def run_windows_script(
    home: Path, key: PublicKey, progress: list[str]
) -> subprocess.CompletedProcess[str]:
    """The standard-user branch with USERPROFILE in `home`, output captured.

    The administrator detection uses Windows-only APIs, so it is replaced by
    `$admin = $false`. The functions that write progress are defined first;
    every line of the script itself runs as sent.
    """
    command = windows_install_command(key)
    assert command.startswith(WINDOWS_PREFIX)
    script = base64.b64decode(command.removeprefix(WINDOWS_PREFIX)).decode("utf-16-le")
    lines = script.splitlines(keepends=True)
    detect = [line for line in lines if line.startswith(("$me = ", "$admin = "))]
    assert len(detect) == 2
    for line in detect:
        script = script.replace(line, "")
    script = "".join(map(noisy, progress)) + "$admin = $false\n" + script
    # Windows targets run Windows PowerShell 5.1; elsewhere pwsh runs the script.
    shell = shutil.which("powershell") or shutil.which("pwsh")
    assert shell is not None, "PowerShell is needed to run the Windows script"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={**os.environ, "USERPROFILE": str(home), "ProgramData": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


# Each example starts PowerShell, about half a second.
@settings(max_examples=2)
@given(
    key=public_keys(),
    state=st.sampled_from(["absent", "empty", "other", "installed"]),
    progress=st.lists(st.sampled_from(list(CMDLETS)), min_size=1, unique=True),
)
def test_windows_install_prints_only_its_status_line(
    key: PublicKey, state: str, progress: list[str]
) -> None:
    other = f"ssh-ed25519 {make_blob('ssh-ed25519', b'\x02' * 32)} other\r\n"
    old = {
        "absent": None,
        "empty": b"",
        "other": other.encode(),
        "installed": f"{other}{key.line}\r\n".encode(),
    }[state]
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        keys_file = home / ".ssh" / "authorized_keys"
        if old is not None:
            keys_file.parent.mkdir()
            keys_file.write_bytes(old)

        result = run_windows_script(home, key, progress)

        assert result.stderr == ""
        assert "CLIXML" not in result.stdout
        assert result.returncode == 0
        assert result.stdout == (ALREADY if state == "installed" else INSTALLED)
        expected = (
            old
            if state == "installed"
            else (old or b"") + (key.line.encode() + b"\r\n")
        )
        assert keys_file.read_bytes() == expected
