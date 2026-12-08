"""A failed alias review keeps every alias the saved state lists as missing.

Property: for any alias machines (shared aliases included) and any saved state
that lists one or more aliases as missing, a startup review that fails shows each
machine whose alias the state lists as missing as Not found and never runs
ssh -G for it, and still resolves and checks every other alias.
"""

import platform
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.aliases import AliasMemory, AliasRecord, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.status import AliasTarget, State

pytestmark = [pytest.mark.usefixtures("no_external_actions", "no_app_connections")]

ALIASES = ("alpha-host", "beta-host", "gamma-host")
RECORD = AliasRecord("192.0.2.10", "dev", 22)
TARGET = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")


class Checker:
    """ssh -G answers from `answers` once `hold` is set; 192.0.2.10 is open."""

    def __init__(
        self, answers: dict[str, AliasTarget | None], hold: threading.Event
    ) -> None:
        self.answers = answers
        self.hold = hold
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        self.hold.wait(30)
        return self.answers.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


def tracked_threads(patch: pytest.MonkeyPatch) -> list[threading.Thread]:
    """Record every thread the app starts, so a test can wait for all of them."""
    started: list[threading.Thread] = []

    def thread(*args, **kwargs) -> threading.Thread:
        started.append(threading.Thread(*args, **kwargs))
        return started[-1]

    patch.setattr(app_module, "Thread", thread)
    return started


async def settled(app: SSHWorkbenchApp, pilot, threads: list[threading.Thread]) -> None:
    """Every check has answered and every answer has been handled."""
    await wait_for(pilot, lambda: State.CHECKING not in symbols(app))
    await wait_for(pilot, lambda: not any(thread.is_alive() for thread in threads))
    # Each answer was queued before its thread ended; a callback queued after
    # them runs once they are handled.
    await pilot.pause()
    handled: list[bool] = []
    app.call_later(handled.append, True)
    await wait_for(pilot, lambda: handled)


def broken(folder: Path, skip: Path | None = None) -> list[str]:
    raise RuntimeError("fictional failure")


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=2 if GATE else settings.default.max_examples)
@given(
    aliases=st.lists(st.sampled_from(ALIASES), min_size=1, max_size=3),
    listed=st.sets(st.sampled_from(ALIASES), min_size=1),
)
async def test_a_failed_review_keeps_the_saved_missing_aliases(
    aliases: list[str], listed: set[str]
) -> None:
    # The saved state also lists an alias no machine uses any more.
    missing = {*listed, "retired-host"}
    hold = threading.Event()
    hold.set()
    machines = tuple(
        Machine(f"machine-{index}", f"Machine {index}", alias=alias)
        for index, alias in enumerate(aliases)
    )
    computer = platform.node()
    saved = AliasMemory(
        tuple(sorted(set(ALIASES) - missing)),
        {alias: RECORD for alias in sorted(missing)},
        {alias: (alias,) for alias in sorted(missing)},
    )
    with (
        tempfile.TemporaryDirectory() as temporary,
        pytest.MonkeyPatch.context() as patch,
    ):
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        (folder / "config").write_text("", encoding="utf-8")
        patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        patch.setattr(app_module, "host_names", broken)
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        state_path(path, computer).write_text(
            format_state(saved, computer), encoding="utf-8"
        )
        threads = tracked_threads(patch)
        checker = Checker(dict.fromkeys(ALIASES, TARGET), hold)
        app = SSHWorkbenchApp(
            machines, config_path=path, file_text=text, checker=checker
        )
        async with app.run_test(size=(60, 16)) as pilot:
            await settled(app, pilot, threads)
            assert symbols(app) == [
                State.NOT_FOUND if alias in missing else State.ONLINE
                for alias in aliases
            ]
            assert set(checker.resolved) == set(aliases) - missing
