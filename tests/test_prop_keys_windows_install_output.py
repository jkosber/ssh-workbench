"""Properties for what the Windows key install prints when one of its steps fails.

Fictional keys only. The script runs with USERPROFILE and ProgramData in a
fresh temporary folder per example, its administrator file is named inside that
folder, and every administrator example fails at or before Set-Acl, so no real
ACL changes.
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

PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "
ERROR = "SSH Workbench: the install stopped with an error: "
RESULTS = (
    "SSH Workbench: key installed.",
    "SSH Workbench: the key was already installed.",
)
ADMIN_FILE = "  $file = Join-Path (Join-Path $env:ProgramData 'ssh') "
ADMIN_FILE += "'administrators_authorized_keys'\n"
# Lines a statement can start with, at the top level or one block deep.
STATEMENT = re.compile(r"(?: {2})?(?:\$|if |foreach |Set-Acl |New-Item |\[IO\.File\])")
# The whitespace .NET's \s matches within the characters drawn here.
SPACE = re.compile(r"[ \t\n\r\x0b\x0c]+")


def blob(key_type: str, payload: bytes = b"\x01" * 32) -> str:
    data = (
        struct.pack(">I", len(key_type))
        + key_type.encode()
        + struct.pack(">I", len(payload))
        + payload
    )
    return base64.b64encode(data).decode()


ED_BLOB = blob("ssh-ed25519")
ED_LINE = f"ssh-ed25519 {ED_BLOB} dev@workstation"
ED_KEY = PublicKey("ssh-ed25519", ED_BLOB, "dev@workstation")


def script_lines(admin: bool, target: Path) -> list[str]:
    """The install script with its administrator detection fixed to `admin`."""
    command = windows_install_command(ED_KEY)
    assert command.startswith(PREFIX)
    script = base64.b64decode(command.removeprefix(PREFIX)).decode("utf-16-le")
    lines = script.splitlines(keepends=True)
    detect = [line for line in lines if line.startswith(("$me = ", "$admin = "))]
    assert len(detect) == 2
    assert script.count(ADMIN_FILE) == 1
    script = script.replace(ADMIN_FILE, f"  $file = '{target}'\n")
    lines = [line for line in script.splitlines(keepends=True) if line not in detect]
    return [f"$admin = ${str(admin).lower()}\n", *lines]


def failure_points(lines: list[str], admin: bool, early: bool = False) -> list[int]:
    """Statements after the trap where a step can fail; when `early`, only
    those outside any block before the result is chosen. An administrator's
    stop at or before Set-Acl."""
    trap = next(i for i, line in enumerate(lines) if line.startswith("trap {"))
    after_trap = trap + 1 if "}" in lines[trap] else lines.index("}\n", trap) + 1
    set_acl = next(i for i, line in enumerate(lines) if "Set-Acl " in line)
    last = set_acl if admin else len(lines) - 1
    if early:
        last = lines.index("if ($found) {\n")
    return [
        i
        for i in range(after_trap, last + 1)
        if STATEMENT.match(lines[i])
        and not (early and lines[i].startswith(" "))
        and not lines[i - 1].rstrip().endswith(("|", "(", ","))
    ]


def run_failing(
    admin: bool, state: str, point: int, message: str, early: bool = False
) -> tuple[int, str, str, str]:
    """Run the script with `throw '<message>'` before the statement at `point`;
    a statement inside a branch the run does not take never throws. An
    administrator run's Set-Acl throws the same message, so it never changes
    an ACL, and its steps before Set-Acl may fail on their own where Windows
    ACL APIs are missing."""
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        target = home / "ssh" / "administrators_authorized_keys"
        if not admin:
            target = home / ".ssh" / "authorized_keys"
        target.parent.mkdir()
        if state == "holds the key":
            target.write_bytes(f"{ED_LINE}\r\n".encode())
        elif state == "holds another line":
            target.write_bytes(b"other")
        lines = script_lines(admin, target)
        points = failure_points(lines, admin, early)
        index = points[point % len(points)]
        indent = lines[index][: len(lines[index]) - len(lines[index].lstrip())]
        quoted = message.replace("'", "''")
        lines.insert(index, f"{indent}throw '{quoted}'\n")
        if admin:
            set_acl = [i for i, line in enumerate(lines) if "Set-Acl " in line]
            assert len(set_acl) == 1
            lines[set_acl[0]] = f"  throw '{quoted}'\n"
        script = "".join(lines)
        shell = shutil.which("powershell") or shutil.which("pwsh")
        assert shell is not None, "PowerShell is needed to run the Windows script"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            env={**os.environ, "USERPROFILE": str(home), "ProgramData": str(home)},
            capture_output=True,
            timeout=60,
            check=False,
        )
        # Only the platform's own line ending is read as one: a carriage
        # return inside the error line would reach the terminal.
        stdout = result.stdout.decode().replace(os.linesep, "\n")
        stderr = result.stderr.decode().replace(os.linesep, "\n")
        return result.returncode, stderr, stdout, lines[index + 1]


STATES = st.sampled_from(["absent", "holds the key", "holds another line"])


@settings(max_examples=5)
@given(admin=st.booleans(), state=STATES, point=st.integers(0, 40))
def test_windows_install_prints_no_result_when_any_step_fails(
    admin: bool, state: str, point: int
) -> None:
    # sshd ignores an administrator file whose ACL step failed, so a result
    # line printed before that step would claim an install that did not happen.
    # The run prints one line: the error when a step failed, else its result.
    code, stderr, stdout, failed = run_failing(admin, state, point, "fictional failure")

    assert stderr == "", failed
    if code == 1 or admin:
        assert not any(result in stdout for result in RESULTS), (failed, stdout)
        assert code == 1, (failed, stdout)
        assert stdout.startswith(ERROR), (failed, stdout)
        assert stdout.count("\n") == 1, (failed, stdout)
    else:
        assert code == 0, (failed, stdout)
        assert stdout.removesuffix("\n") in RESULTS, (failed, stdout)


# Line breaks first: a failure shrinks toward one.
MESSAGES = st.text(
    alphabet=st.sampled_from(
        ["\n", "\r", "\t", "\x0b", "\x0c"] + [chr(c) for c in range(0x20, 0x7F)]
    ),
    max_size=80,
).filter(lambda text: SPACE.sub("", text) != "")


@settings(max_examples=3)
@given(message=MESSAGES, point=st.integers(0, 40))
def test_windows_install_error_prints_as_one_line_whatever_its_text(
    message: str, point: int
) -> None:
    code, stderr, stdout, failed = run_failing(False, "absent", point, message, True)

    assert (code, stderr) == (1, ""), failed
    assert stdout == f"{ERROR}{SPACE.sub(' ', message)}\n", failed
    assert stdout.count("\n") == 1
