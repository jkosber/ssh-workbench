"""Property: ssh -G's stderr never delays or changes resolve_alias (fix e39b934).

`ssh -G` runs `Match exec` commands with stdout sent to /dev/null and stderr
inherited, so a command that keeps running holds ssh's stderr open after ssh
has exited. Captured, that pipe made the call wait for the command, past the
point where ssh had printed its answer. A fictional local child stands in for
ssh; no real SSH config, ssh binary or network is used.
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import status
from ssh_workbench.status import AliasTarget, resolve_alias

REAL_POPEN = subprocess.Popen
# The Match exec stand-in holds stderr until the test releases it, so no check
# depends on how long anything takes. This cap is only a safety net for a run
# that never releases it; it is longer than resolve_alias's own 10 s timeout.
HOLD_SECONDS = 60

# Stands in for ssh -G: writes the drawn stderr, starts a Match exec child
# with ssh's stdin and stdout pointed at the null device and stderr inherited,
# prints the drawn configuration and exits.
FAKE_SSH = """
import json, subprocess, sys
from pathlib import Path

here = Path(__file__).parent
payload = json.loads((here / "payload.json").read_text(encoding="utf-8"))
sys.stderr.buffer.write(payload["stderr"].encode("utf-8"))
sys.stderr.flush()
subprocess.Popen(
    [sys.executable, str(here / "hold.py"), str(payload["hold"])],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
)
sys.stdout.buffer.write(payload["stdout"].encode("utf-8"))
sys.stdout.flush()
"""

# Holds the inherited stderr until the test releases it, or until the safety
# cap of HOLD_SECONDS passes, then records which came first.
HOLD = """
import sys, time
from pathlib import Path

here = Path(__file__).parent
end = time.monotonic() + float(sys.argv[1])
while not (here / "release").exists() and time.monotonic() < end:
    time.sleep(0.01)
(here / "outcome.tmp").write_text(
    "released" if (here / "release").exists() else "held to the end"
)
(here / "outcome.tmp").replace(here / "outcome")
"""

hosts = st.one_of(
    st.sampled_from(["192.0.2.40", "2001:db8::7", "lab.example"]),
    st.from_regex(r"[a-z][a-z0-9-]{0,10}\.example", fullmatch=True),
)
users = st.from_regex(r"[a-z_][a-z0-9_-]{0,8}", fullmatch=True)
keys = st.lists(st.from_regex(r"~/\.ssh/id_[a-z0-9_]{1,8}", fullmatch=True), max_size=3)
# Anything ssh or a Match exec command might print, from nothing to more than
# a pipe buffer holds.
stderr_texts = st.one_of(
    st.text(max_size=40),
    st.builds(lambda line: line * 4000, st.text(min_size=1, max_size=30)),
)


@st.composite
def ssh_g_outputs(draw) -> tuple[str, AliasTarget]:
    """An `ssh -G` answer, its lines in any order, and the target it names."""
    host, port, user = draw(hosts), draw(st.integers(1, 65535)), draw(users)
    jump = draw(st.sampled_from(["none", "bastion.example"]))
    command = draw(st.sampled_from(["none", "ssh -W %h:%p bastion.example"]))
    identity_files = draw(keys)
    identities_only = draw(st.booleans())
    lines = [
        f"user {user}",
        f"hostname {host}",
        f"port {port}",
        f"proxyjump {jump}",
        f"proxycommand {command}",
        f"identitiesonly {'yes' if identities_only else 'no'}",
        "stricthostkeychecking ask",
    ]
    order = draw(st.permutations(range(len(lines))))
    # IdentityFile lines keep their relative order; SSH offers keys in order.
    body = [lines[index] for index in order]
    at = draw(st.integers(0, len(body)))
    body[at:at] = [f"identityfile {key}" for key in identity_files]
    target = AliasTarget(
        host,
        port,
        jump != "none" or command != "none",
        user,
        tuple(identity_files),
        identities_only,
    )
    return "\n".join(body) + "\n", target


@settings(max_examples=10)
@given(answer=ssh_g_outputs(), stderr=stderr_texts)
def test_a_child_holding_stderr_never_delays_or_changes_the_answer(
    answer: tuple[str, AliasTarget], stderr: str
) -> None:
    """For any ssh -G answer and any stderr, with a Match exec child still
    holding stderr open: resolve_alias returns the answer's target while the
    child is still running, before it lets go of stderr."""
    stdout, target = answer
    with (
        tempfile.TemporaryDirectory(prefix="ssh-workbench-g-") as folder,
        pytest.MonkeyPatch.context() as patch,
    ):
        here = Path(folder)
        (here / "fake_ssh.py").write_text(FAKE_SSH, encoding="utf-8")
        (here / "hold.py").write_text(HOLD, encoding="utf-8")
        (here / "payload.json").write_text(
            json.dumps({"stdout": stdout, "stderr": stderr, "hold": HOLD_SECONDS}),
            encoding="utf-8",
        )

        def popen(command: list[str], **options: object) -> object:
            assert command[0] == "fictional-ssh"
            return REAL_POPEN(
                [sys.executable, str(here / "fake_ssh.py"), *command[1:]], **options
            )

        patch.setattr(status, "find_ssh", lambda: "fictional-ssh")
        patch.setattr(status.subprocess, "Popen", popen)
        try:
            result = resolve_alias("lab-host")
            # Still running: the child had not let go of stderr when the
            # answer came back.
            early = not (here / "outcome").exists()
        finally:
            (here / "release").touch()
            deadline = time.monotonic() + HOLD_SECONDS + 10
            while not (here / "outcome").exists() and time.monotonic() < deadline:
                time.sleep(0.01)
        outcome = (here / "outcome").read_text()
    assert result == target
    assert early and outcome == "released", outcome
