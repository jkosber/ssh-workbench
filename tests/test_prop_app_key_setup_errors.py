"""K keeps every expected key-setup error on the browser, never a crash.

Two families of error are drawn. A direct machine whose key sits under "~"
needs the home folder before the picker opens; when it cannot be found, K
reports that and opens nothing. Inside the terminal handoff, looking up ssh or
ssh-keygen can fail with any OS error; it must be reported as a launch error
and the app must keep running, since an exception escaping the handoff skips
the terminal's resumption. ssh, ssh-keygen, keys and the SSH folder are all
fictional; each example has its own temporary folder and patches.
"""

import base64
import errno
import os
import struct
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.drivers.headless_driver import HeadlessDriver

from ssh_workbench import app as app_module
from ssh_workbench import ssh
from ssh_workbench.app import ResultSlot, SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import KeySetup
from ssh_workbench.keys import PublicKey

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

MACHINE_IDS = st.from_regex(r"[a-z0-9]{1,8}(?:-[a-z0-9]{1,8}){0,1}", fullmatch=True)
USERS = st.none() | st.from_regex(r"[a-z_][a-z0-9_-]{0,7}", fullmatch=True)
PORTS = st.none() | st.integers(1, 65535)
ADDRESSES = st.sampled_from(["192.0.2.61", "2001:db8::61", "box.example"])
HOME_KEYS = st.tuples(
    st.sampled_from(["~\\", "~/"]),
    st.lists(
        st.from_regex(r"[A-Za-z0-9_-]{1,8}", fullmatch=True), min_size=1, max_size=3
    ),
    st.sampled_from(["/", "\\"]),
).map(lambda drawn: drawn[0] + drawn[2].join(drawn[1]))
LOOKUP_ERRORS = st.builds(
    lambda kind, number, name: kind(number, "fictional failure", name),
    st.sampled_from(
        [OSError, PermissionError, FileNotFoundError, NotADirectoryError, TimeoutError]
    ),
    st.sampled_from([errno.EACCES, errno.ENOENT, errno.ELOOP, errno.EIO]),
    st.sampled_from(["/fictional/bin/ssh", "C:\\Fictional\\ssh.exe"]),
)
LAUNCH_ERROR = "Could not start {}. Check its installation and executable permissions."


def public_line(seed: int) -> str:
    data = (
        struct.pack(">I", 11)
        + b"ssh-ed25519"
        + struct.pack(">I", 32)
        + bytes([seed]) * 32
    )
    return PublicKey("ssh-ed25519", base64.b64encode(data).decode(), "a").line


class Native:
    """Records every handed-off command and runs none."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str], name: str = "SSH") -> int:
        self.calls.append(list(arguments))
        return 0


def connection_status(app: SSHWorkbenchApp) -> str:
    return app.query_one("#connection-status", ResultSlot).message


def prepare(
    root: Path, patch: pytest.MonkeyPatch, machine: Machine, native: Native
) -> tuple[Path, str]:
    """A fictional SSH folder with one key, a machine file and a terminal that
    can be handed off. ssh and ssh-keygen are looked up for real, in a
    substituted PATH search."""
    folder = root / "ssh"
    folder.mkdir()
    (folder / "config").write_text("", encoding="ascii")
    (folder / "id_a.pub").write_text(public_line(1) + "\n", encoding="ascii")
    patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    path = root / "machines.toml"
    text = format_machines((machine,))
    path.write_text(text, encoding="utf-8")
    patch.setattr(app_module, "run_native", native)
    patch.setattr(HeadlessDriver, "can_suspend", property(lambda self: True))
    patch.setattr(HeadlessDriver, "suspend_application_mode", lambda self: None)
    patch.setattr(HeadlessDriver, "resume_application_mode", lambda self: None)
    return path, text


# push_screen makes a screen current before it has composed its widgets.
def showing_picker(app: SSHWorkbenchApp) -> bool:
    return isinstance(app.screen, KeySetup) and app.screen.is_mounted


async def run_k(app: SSHWorkbenchApp) -> str:
    """Press K and return the result it reports.

    An exception that escapes the app is turned into an assertion failure.
    """
    try:
        async with app.run_test() as pilot:
            await pilot.press("k")
            await wait_for(
                pilot,
                lambda: not app.is_running or "Machine 1:" in connection_status(app),
            )
            assert app.is_running, "the app stopped during key setup"
            assert not isinstance(app.screen, KeySetup)
            return connection_status(app)
    except AssertionError:
        raise
    except Exception as error:
        pytest.fail(f"key setup let {error!r} escape the app")


@settings(max_examples=2)
@given(
    machine_id=MACHINE_IDS,
    user=USERS,
    port=PORTS,
    address=ADDRESSES,
    key=HOME_KEYS,
)
async def test_a_home_key_without_a_home_folder_is_reported(
    machine_id: str, user: str | None, port: int | None, address: str, key: str
) -> None:
    machine = Machine(
        machine_id, "Fictional", user=user, addresses=(address,), port=port, key=key
    )
    native = Native()

    def no_home(cls: type[Path]) -> Path:
        raise RuntimeError("no home folder")

    with (
        tempfile.TemporaryDirectory() as root,
        pytest.MonkeyPatch.context() as patch,
    ):
        path, text = prepare(Path(root), patch, machine, native)
        patch.setattr(Path, "home", classmethod(no_home))
        app = SSHWorkbenchApp((machine,), config_path=path, file_text=text)
        status = await run_k(app)

        assert status == (
            "Could not find your home folder for this machine's key. "
            f"Machine 1: {machine_id}"
        )
        assert native.calls == []
        assert path.read_text(encoding="utf-8") == text


def failing_which(tool: str, step: str, error: OSError):
    """A shutil whose lookup of `tool` raises `error` at `step`."""

    def which(command: str) -> str | None:
        if os.path.basename(command).removesuffix(".exe") != tool:
            return None
        bare = os.path.dirname(command) == ""
        if step == "search" or not bare:
            raise error
        # A relative answer makes the lookup search absolute entries only.
        return "relative/" + command

    return SimpleNamespace(which=which)


ATTEMPT = st.tuples(st.sampled_from(["search", "absolute search"]), LOOKUP_ERRORS)


@settings(max_examples=2)
@given(
    machine_id=MACHINE_IDS,
    user=USERS,
    # Creating a key starts with ssh-keygen; using id_a starts with ssh.
    order=st.permutations([False, True]),
    attempts=st.lists(ATTEMPT, min_size=2, max_size=2),
)
async def test_a_tool_lookup_error_in_the_handoff_is_reported(
    machine_id: str,
    user: str | None,
    order: list[bool],
    attempts: list[tuple[str, OSError]],
) -> None:
    native = Native()
    machine = Machine(machine_id, "Fictional", user=user, addresses=("192.0.2.62",))
    with (
        tempfile.TemporaryDirectory() as root,
        pytest.MonkeyPatch.context() as patch,
    ):
        path, text = prepare(Path(root), patch, machine, native)
        patch.setenv("PATH", os.path.join(os.path.abspath(os.sep), "fictional-bin"))
        app = SSHWorkbenchApp((machine,), config_path=path, file_text=text)
        reported = []
        try:
            async with app.run_test() as pilot:
                # The app stays usable: a second K after the first error works.
                for create, (step, error) in zip(order, attempts, strict=True):
                    tool = "ssh-keygen" if create else "ssh"
                    patch.setattr(ssh, "shutil", failing_which(tool, step, error))
                    before = connection_status(app)
                    await pilot.press("k")
                    await wait_for(pilot, lambda: showing_picker(app))
                    await pilot.press(*(["down", "enter"] if create else ["enter"]))
                    await wait_for(
                        pilot,
                        lambda: not app.is_running or connection_status(app) != before,
                    )
                    assert app.is_running, "the app stopped during key setup"
                    assert not isinstance(app.screen, KeySetup)
                    reported.append(connection_status(app))
        except AssertionError:
            raise
        except Exception as error:
            pytest.fail(f"key setup let {error!r} escape the app")

        labels = ["ssh-keygen" if create else "SSH" for create in order]
        assert reported == [
            f"{LAUNCH_ERROR.format(label)} Machine 1: {machine_id}" for label in labels
        ]
        assert native.calls == []
        assert path.read_text(encoding="utf-8") == text
