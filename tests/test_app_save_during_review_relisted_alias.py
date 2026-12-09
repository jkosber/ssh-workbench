"""A save during an R review never shows Alias not found for an alias that the
review finds listed again (roadmap backlog, from Task 21).

The alias vanished from the fictional SSH config, so startup marks it missing;
the config lists it again and R starts a review. A form save of another machine
while that review runs leaves the alias Checking, as R itself does, and it
stays Checking until its ssh -G answers.
"""

import platform
import threading
from pathlib import Path

import pytest
from support import wait_for
from textual.widgets import ListView

from ssh_workbench import app as app_module
from ssh_workbench.aliases import AliasMemory, AliasRecord, format_state, state_path
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.forms import MachineForm
from ssh_workbench.status import AliasTarget, State

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

ALIAS = "alpha-host"
TARGET = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")
MACHINES = (
    Machine("alpha", "Alpha", alias=ALIAS),
    Machine("lab", "Lab", addresses=("192.0.2.50",)),
)


class Checker:
    """ssh -G answers once `answer` is set; 192.0.2.10 is open."""

    def __init__(self) -> None:
        self.answer = threading.Event()
        self.answer.set()

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.answer.wait(30)
        return TARGET

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def symbols(app: SSHWorkbenchApp) -> list[State]:
    return [widget.state for widget in app.query(StatusSymbol)]


async def test_a_save_during_r_keeps_a_relisted_alias_checking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    config = folder / "config"
    config.write_text("Host other-host\n    HostName 192.0.2.20\n", encoding="utf-8")
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    path = tmp_path / "machines.toml"
    text = format_machines(MACHINES)
    path.write_text(text, encoding="utf-8")
    computer = platform.node()
    # The last run saw the alias listed and recorded where it pointed.
    state_path(path, computer).write_text(
        format_state(
            AliasMemory((ALIAS,), {ALIAS: AliasRecord("192.0.2.10", "dev", 22)}, {}),
            computer,
        ),
        encoding="utf-8",
    )
    # The R review waits, after reading the SSH config, until released.
    review = threading.Event()
    review.set()
    real_review = app_module.review

    def held_review(*args, **kwargs):
        review.wait(30)
        return real_review(*args, **kwargs)

    monkeypatch.setattr(app_module, "review", held_review)
    checker = Checker()
    app = SSHWorkbenchApp(MACHINES, config_path=path, file_text=text, checker=checker)
    async with app.run_test() as pilot:
        await wait_for(pilot, lambda: symbols(app) == [State.NOT_FOUND, State.OFFLINE])

        config.write_text(f"Host {ALIAS}\n    HostName 192.0.2.10\n", encoding="utf-8")
        review.clear()
        checker.answer.clear()
        assert app.check_action("refresh", ()) is True
        app.action_refresh()
        await wait_for(pilot, lambda: symbols(app)[0] is State.CHECKING)

        # Save the other machine while the review waits.
        app.query_one(ListView).index = 1
        await pilot.press("e")
        await wait_for(
            pilot, lambda: isinstance(app.screen, MachineForm) and app.screen.is_mounted
        )
        rounds = app._round
        await pilot.press("ctrl+s")
        await wait_for(
            pilot,
            lambda: (
                len(app.screen_stack) == 1
                and app._round > rounds
                and not app._rebuilding
            ),
        )
        after_save = symbols(app)[0]

        review.set()
        await wait_for(pilot, lambda: not app._reviewing)
        await pilot.pause()
        before_answer = symbols(app)[0]

        checker.answer.set()
        await wait_for(pilot, lambda: symbols(app)[0] is not State.CHECKING)
        answered = symbols(app)[0]

    assert after_save is State.CHECKING
    assert before_answer is State.CHECKING
    assert answered is State.ONLINE
