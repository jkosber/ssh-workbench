"""Properties of K in scripts/check_links.py, run headless with native tools
replaced by recorders.

The link fixture promises that no SSH configuration and no SSH are used. Each
example draws a fixture machine, a set of fictional public keys and whether
they sit in HOME's .ssh folder or in a folder SSH_WORKBENCH_SSH_DIR names, as an
operator's shell may have it set: K must offer only its own Create choice, and
Enter on it must end in the fixture's result line with the terminal handed
back, never reaching a native tool. The recorders answer instead of running
anything, so nothing real is read or run even when the property fails.
"""

import asyncio
import base64
import importlib.util
import os
import socket
import struct
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.drivers.headless_driver import HeadlessDriver
from textual.widgets import ListView

from ssh_workbench import app as app_module
from ssh_workbench import keys, ssh
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey, new_key_path

ROOT = Path(__file__).resolve().parents[1]
CHECK_LINKS = ROOT / "scripts" / "check_links.py"
# The bindings K's steps call (app and keys import their own) and ssh.py's own,
# with what each recorder answers in place of a real lookup or run.
NATIVE = (
    (app_module, "find_ssh", "/fictional/ssh"),
    (app_module, "run_native", 1),
    (keys, "find_ssh_keygen", "/fictional/ssh-keygen"),
    (ssh, "find_ssh", "/fictional/ssh"),
    (ssh, "find_ssh_keygen", "/fictional/ssh-keygen"),
    (ssh, "run_native", 1),
)
RESULT = "Key setup is disabled in this link fixture."


def load_check_links() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_links_key_setup_under_test", CHECK_LINKS
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Importing the script installs no guard; main() does.
CHECK_LINKS_MODULE = load_check_links()
MACHINE_COUNT = len(CHECK_LINKS_MODULE.MACHINES)


def key_line(fill: int, comment: str) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([fill]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), comment).line


KEY_FILES = st.dictionaries(
    st.text(alphabet="abc0123_", min_size=1, max_size=8).map(lambda s: f"id_{s}"),
    st.integers(min_value=0, max_value=255),
    max_size=3,
)


def unexpected(*args: object, **kwargs: object) -> None:
    pytest.fail("The link fixture attempted a socket connection")


def run_k(
    index: int, folder: Path, override: Path | None
) -> tuple[int | None, list[str], list[tuple[str, bool, list[str]]], list[Mock]]:
    """Run check_links.main() headless: K on machine `index`, then Enter on its
    Create choice when that is the only choice, else Escape.

    Returns main()'s result, the picker's choice labels, what Enter left (result line,
    whether the app runs, the suspend events) and the native recorders.
    """
    events: list[str] = []
    options: list[str] = []
    seen: list[tuple[str, bool, list[str]]] = []
    recorders = [
        Mock(name=f"{owner.__name__}.{name}", return_value=answer)
        for owner, name, answer in NATIVE
    ]

    async def press_k(app: SSHWorkbenchApp) -> None:
        # The Windows loop's local socket pair exists before these guards.
        with (
            patch.object(socket.socket, "connect", unexpected),
            patch.object(socket.socket, "connect_ex", unexpected),
        ):
            async with app.run_test(size=(80, 24)) as pilot:
                machines = app.query_one("#machine-list", ListView)
                await wait_for(pilot, lambda: machines.index == 0)
                # K reads the list's index; set it rather than pressing Down
                # once per machine.
                machines.index = index
                await wait_for(pilot, lambda: machines.index == index)
                await pilot.press("k")
                await wait_for(pilot, lambda: showing(app, KeySetup))
                choices = app.screen.choices
                options.extend(choice.label for choice in choices)
                if len(choices) == 1 and choices[0].create:
                    await pilot.press("enter")
                else:
                    await pilot.press("escape")
                await wait_for(
                    pilot, lambda: not app.is_running or not showing(app, KeySetup)
                )
                status = app.query_one("#connection-status", ResultSlot).message
                seen.append((status, app.is_running, list(events)))
                await pilot.press("q")

    check_links = load_check_links()
    environment = {"HOME": str(folder / "home"), "USERPROFILE": str(folder / "home")}
    with (
        patch.dict(os.environ, environment),
        patch.object(tempfile, "tempdir", str(folder / "temp")),
        patch.object(sys, "argv", [str(CHECK_LINKS)]),
        patch.object(HeadlessDriver, "can_suspend", property(lambda self: True)),
        patch.object(
            HeadlessDriver,
            "suspend_application_mode",
            lambda self: events.append("suspend"),
        ),
        patch.object(
            HeadlessDriver,
            "resume_application_mode",
            lambda self: events.append("resume"),
        ),
        patch.object(SSHWorkbenchApp, "run", lambda app: asyncio.run(press_k(app))),
    ):
        if override is None:
            os.environ.pop("SSH_WORKBENCH_SSH_DIR", None)
        else:
            os.environ["SSH_WORKBENCH_SSH_DIR"] = str(override)
        for (owner, name, _), recorder in zip(NATIVE, recorders, strict=True):
            patch.object(owner, name, recorder).start()
        try:
            result = check_links.main()
        finally:
            # main() keeps its guards for a dedicated process; this is pytest's.
            patch.stopall()
    return result, options, seen, recorders


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.usefixtures("no_external_actions")
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    index=st.integers(min_value=0, max_value=MACHINE_COUNT - 1),
    key_files=KEY_FILES,
    in_override=st.booleans(),
)
def test_k_in_the_link_check_offers_only_create_and_enter_ends_in_a_result_line(
    index: int, key_files: dict[str, int], in_override: bool
) -> None:
    machine = CHECK_LINKS_MODULE.MACHINES[index]
    with tempfile.TemporaryDirectory(prefix="prop-check-links-") as directory:
        folder = Path(directory)
        (folder / "temp").mkdir()
        keys_folder = folder / ("operator-ssh" if in_override else "home/.ssh")
        keys_folder.mkdir(parents=True)
        (folder / "home").mkdir(exist_ok=True)
        for name, fill in key_files.items():
            (keys_folder / f"{name}.pub").write_text(
                key_line(fill, "example") + "\n", "ascii"
            )
        before = sorted(path.name for path in keys_folder.iterdir())

        result, options, seen, recorders = run_k(
            index, folder, keys_folder if in_override else None
        )

        after = sorted(path.name for path in keys_folder.iterdir())
    create = f"Create a new key: {new_key_path(Path(), machine.id).name}"
    assert options == [create], options
    assert seen == [
        (f"{RESULT} Machine {index + 1}: {machine.id}", True, ["suspend", "resume"])
    ], seen
    assert [recorder for recorder in recorders if recorder.called] == []
    assert after == before
    assert result == 0
