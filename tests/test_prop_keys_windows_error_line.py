"""Any error in the Windows install script reaches the terminal as one plain
line and status 1 (fix fc56a41).

sshd runs the command without a console, so its output is captured; Windows
PowerShell writes an uncaught error there as a CLIXML block. For any error, at
any of the script's top-level steps or from the file system, the script must
print one line naming it and exit 1. The administrator detection is replaced
by a standard user, so no ACL is touched, and USERPROFILE and ProgramData name
a fresh temporary folder per example. Everything is fictional.
"""

import base64
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.keys import PublicKey, windows_install_command

COMMAND_START = "powershell -NoProfile -NonInteractive -EncodedCommand "
LEAD = "SSH Workbench: the install stopped with an error: "


def blob(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return base64.b64encode(data).decode()


KEY = PublicKey("ssh-ed25519", blob(7), "dev@workstation")


def standard_user_script() -> list[str]:
    """The script's lines, with the administrator detection replaced."""
    command = windows_install_command(KEY)
    assert command.startswith(COMMAND_START)
    encoded = command.removeprefix(COMMAND_START)
    script = base64.b64decode(encoded).decode("utf-16-le").splitlines()
    detect = [line for line in script if line.startswith(("$me = ", "$admin = "))]
    assert len(detect) == 2
    return ["$admin = $false", *(line for line in script if line not in detect)]


SCRIPT = standard_user_script()
# Where a statement can be put: before each top-level statement from the key
# line on. The last line prints the result, so nothing goes after it.
STEPS = [
    index
    for index, line in enumerate(SCRIPT)
    if index >= SCRIPT.index(next(s for s in SCRIPT if s.startswith("$key = ")))
    and line[:1] not in ("", " ", "}")
]
WORDS = st.lists(
    st.text(alphabet="abcXYZ019.:", min_size=1, max_size=8), min_size=1, max_size=4
)
# PowerShell escapes inside double quotes; each is whitespace.
BREAKS = st.lists(st.sampled_from([" ", "  ", "`t", "`n", "`r`n"]), min_size=3)


@st.composite
def failures(draw: st.DrawFn) -> tuple[str, str | None, int | None, str | None]:
    """(kind, statement to insert, where, the error message it gives, if fixed)."""
    kind = draw(
        st.sampled_from(
            [
                "throw",
                "write-error",
                "missing-item",
                "dotnet",
                "keys-folder",
                "ssh-file",
            ]
        )
    )
    if kind in ("keys-folder", "ssh-file"):
        return kind, None, None, None
    step = draw(st.sampled_from(STEPS))
    if kind in ("throw", "write-error"):
        words = draw(WORDS)
        breaks = draw(BREAKS)
        text = words[0] + "".join(
            gap + word for gap, word in zip(breaks, words[1:], strict=False)
        )
        verb = "throw" if kind == "throw" else "Write-Error"
        return kind, f'{verb} "{text}"', step, " ".join(words)
    if kind == "missing-item":
        line = "Get-Item -LiteralPath (Join-Path $env:USERPROFILE 'missing-item')"
    else:
        line = "[IO.File]::ReadAllBytes((Join-Path $env:USERPROFILE 'missing-file'))"
    return kind, line, step, None


def run(home: Path, lines: list[str]) -> subprocess.CompletedProcess[str]:
    # Windows targets run Windows PowerShell 5.1; elsewhere pwsh runs the script.
    shell = shutil.which("powershell") or shutil.which("pwsh")
    assert shell is not None, "PowerShell is needed to run the Windows script"
    script = "\n".join(lines) + "\n"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={**os.environ, "USERPROFILE": str(home), "ProgramData": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@settings(max_examples=4)
@given(failures())
def test_any_windows_install_error_reaches_the_terminal_as_one_plain_line(
    failure: tuple[str, str | None, int | None, str | None],
) -> None:
    kind, statement, step, message = failure
    lines = list(SCRIPT)
    if statement is not None and step is not None:
        lines.insert(step, statement)
    with tempfile.TemporaryDirectory() as root:
        home = Path(root)
        if kind == "keys-folder":
            (home / ".ssh" / "authorized_keys").mkdir(parents=True)
        elif kind == "ssh-file":
            (home / ".ssh").write_text("a file where the folder belongs\n", "ascii")

        result = run(home, lines)

    assert (result.returncode, result.stderr) == (1, ""), result.stdout
    if message is not None:
        assert result.stdout == f"{LEAD}{message}\n"
    else:
        assert re.fullmatch(re.escape(LEAD) + r"\S[^\r\n]*\n", result.stdout), (
            result.stdout
        )
