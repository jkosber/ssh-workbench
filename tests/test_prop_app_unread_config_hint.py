"""Property: K for an alias whose SSH config couldn't be read (ssh -G gave no
answer) says so on every choice, and a login test's result, passing or failing,
carries that sentence. A passing test may have used another key, since SSH is
free to offer the keys its config names. Everything is fictional and
substituted: no real ssh, ssh-keygen, key, SSH folder or machine file.
"""

import base64
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import app as app_module
from ssh_workbench import keys
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.forms import KeyPlan
from ssh_workbench.keys import PublicKey
from ssh_workbench.ssh import ctrl_c_count, interrupted

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

SSH = "/fictional/ssh"
KEYGEN = "/fictional/ssh-keygen"

# Valid machine IDs; an alias of the same form.
names = st.from_regex(r"[a-z0-9]{1,6}(-[a-z0-9]{1,6}){0,2}", fullmatch=True)
key_names = st.lists(
    st.from_regex(r"id_test_[a-z0-9]{1,8}", fullmatch=True), unique=True, max_size=3
)
statuses = st.integers(0, 255).filter(lambda status: not interrupted(status))


def public_line(seed: int, comment: str) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed % 256]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), comment).line


def unread(alias: str) -> str:
    return (
        f"Your SSH config couldn't be read for {alias}, so Workbench can't tell "
        "whether it names this key."
    )


class Native:
    """Answers each step with its status; ssh-keygen writes a fictional pair."""

    def __init__(self, test_status: int) -> None:
        self.test_status = test_status
        self.steps: list[str] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        if arguments[0] == KEYGEN:
            self.steps.append("keygen")
            private = Path(arguments[arguments.index("-f") + 1])
            private.write_text("fictional private half\n", encoding="ascii")
            Path(f"{private}.pub").write_text(
                public_line(200, "fictional") + "\n", encoding="ascii"
            )
            return 0
        if arguments[-1] == "exit":
            self.steps.append("test")
            return self.test_status
        self.steps.append("install")
        return 0


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=25 if GATE else settings.default.max_examples)
@given(
    alias=names,
    machine_id=names,
    existing=key_names,
    pick=st.integers(0, 3),
    windows=st.booleans(),
    status=statuses,
)
def test_every_choice_and_result_says_the_config_could_not_be_read(
    alias: str,
    machine_id: str,
    existing: list[str],
    pick: int,
    windows: bool,
    status: int,
) -> None:
    machine = Machine(machine_id, "Fictional", alias=alias)
    app = SSHWorkbenchApp([machine])
    sentence = unread(alias)
    with tempfile.TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as mp:
        folder = Path(temporary)
        for seed, name in enumerate(existing):
            (folder / f"{name}.pub").write_text(
                public_line(seed, name) + "\n", encoding="ascii"
            )
        native = Native(status)
        mp.setattr(app_module, "run_native", native)
        mp.setattr(app_module, "find_ssh", lambda: SSH)
        mp.setattr(keys, "find_ssh_keygen", lambda: KEYGEN)
        # ssh -G gave no answer for the alias.
        choices = app._key_choices(machine, None, folder)
        assert len(choices) == len(existing) + 1
        assert [(choice.note, choice.hint) for choice in choices] == [
            (sentence, sentence)
        ] * len(choices)
        choice = choices[pick % len(choices)]
        message, works = app._key_steps(
            machine, KeyPlan(choice, windows), machine.key, ctrl_c_count()
        )
    assert native.steps[-2:] == ["install", "test"]
    if status == 0:
        assert (message, works) == (
            f"Key-only login works, but SSH may have used another key. {sentence}",
            True,
        )
    else:
        assert (message, works) == (
            "The key was installed, but key-only login failed (SSH exited with "
            f"status {status}). {sentence}",
            False,
        )
