"""A key the SSH config names only by its `.pub` gets the agent hint on a
failed login test, and only then.

SSH reads a key named only by its `.pub` through an agent alone. For any
IdentityFile list over keys in the SSH folder, written with `~/` or in full,
each key the config offers says so when key-only login fails exactly when no
entry names the key itself; a key the config names directly, and any test
that passes, get no hint. Everything is fictional and substituted: no real
ssh, key, SSH folder or machine file; the app is built but never run.
"""

import base64
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.forms import KeyPlan
from ssh_workbench.keys import PublicKey
from ssh_workbench.status import AliasTarget

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

SSH = "/fictional/ssh"
GARDEN = Machine("garden", "Garden", alias="garden-host")
KEYS = ("id_a", "id_b", "my key")
OFFERED = " (your SSH config offers this)"
# One IdentityFile entry: the key, whether it names the .pub, whether in full.
ENTRIES = st.tuples(st.sampled_from(KEYS), st.booleans(), st.booleans())


def public_key(seed: int, comment: str) -> PublicKey:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), comment)


def agent_hint(name: str, private: Path) -> str:
    value = f'"{private}"' if " " in str(private) else str(private)
    return (
        f"Your SSH config names {name}.pub for garden-host, which SSH uses only "
        "through an agent that holds the key; without one, add this line under "
        f"Host garden-host: IdentityFile {value}"
    )


@given(
    entries=st.lists(ENTRIES, min_size=1, max_size=5),
    status=st.sampled_from((0, 1, 255)),
)
def test_only_a_key_named_by_its_pub_alone_gets_the_agent_hint(
    entries: list[tuple[str, bool, bool]],
    status: int,
) -> None:
    calls: list[list[str]] = []

    def native(arguments: list[str], name: str = "SSH") -> int:
        calls.append(list(arguments))
        # The login test ends with `exit`; the install exits 0.
        return status if arguments[-1] == "exit" else 0

    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as temp:
        patch.setattr(app_module, "run_native", native)
        patch.setattr(app_module, "find_ssh", lambda: SSH)
        folder = Path(temp) / "ssh"
        folder.mkdir()
        for seed, name in enumerate(KEYS, start=1):
            (folder / f"{name}.pub").write_text(
                public_key(seed, name).line + "\n", encoding="ascii"
            )
        values = tuple(
            (str(folder / name) if full else f"~/ssh/{name}") + (".pub" if pub else "")
            for name, pub, full in entries
        )
        named = list(dict.fromkeys(name for name, _, _ in entries))
        by_key = {name for name, pub, _ in entries if not pub}
        target = AliasTarget("192.0.2.10", 22, proxied=False, identity_files=values)
        app = SSHWorkbenchApp((GARDEN,))

        choices = app._key_choices(GARDEN, target, folder)

        offered = [choice for choice in choices if choice.label.endswith(OFFERED)]
        assert [choice.private for choice in offered] == [
            folder / name for name in named
        ]
        for name, choice in zip(named, offered, strict=True):
            pressed = app_module.ctrl_c_count()
            result = app._key_steps(GARDEN, KeyPlan(choice, False), None, pressed)
            if status == 0:
                assert result == ("Key login works.", True), values
                continue
            message = (
                "The key was installed, but key-only login failed "
                f"(SSH exited with status {status})."
            )
            if name not in by_key:
                message += f" {agent_hint(name, folder / name)}"
            assert result == (message, False), values
    assert len(calls) == 2 * len(named)
