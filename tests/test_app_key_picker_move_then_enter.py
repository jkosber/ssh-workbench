"""Keys in K's key picker act in the order they arrive.

One console read can hand Textual several keys back to back. A move in the key
list, or a move and Space in the target system list, that arrives before Enter
has taken effect by the time Enter is handled, so Enter starts key setup with
the key and the system those keys reached. A key after Enter or Escape changes
nothing and gives no second answer. Fictional keys and files in tmp_path only.
"""

from pathlib import Path

import pytest
from support import showing, wait_for
from textual import events
from textual.widgets import RadioButton

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines, parse_machines
from ssh_workbench.forms import KeyChoice, KeyPlan, KeySetup

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

GARDEN = Machine("garden", "Garden", user="dev", addresses=("192.0.2.60",))
SSH = Path("~/.ssh")
CHOICES = [
    KeyChoice(SSH / "id_a", "id_a.pub"),
    KeyChoice(SSH / "id_b", "id_b.pub"),
    KeyChoice(SSH / "id_ed25519_garden", "Create a new key: id_ed25519_garden", True),
]
CHARACTERS = {"enter": "\r", "escape": "\x1b", "tab": "\t", "space": " "}


@pytest.mark.parametrize(
    ("keys", "answer"),
    [
        (["down", "enter"], KeyPlan(CHOICES[1], False)),
        (["down", "down", "enter"], KeyPlan(CHOICES[2], False)),
        # Tab moves to the system list; Down then Space picks Windows.
        (["tab", "down", "space", "enter"], KeyPlan(CHOICES[0], True)),
        (["down", "tab", "down", "space", "enter"], KeyPlan(CHOICES[1], True)),
        # Down fills the ring it reaches; Enter in the system list then starts,
        # it never only toggles a system.
        (["tab", "down", "enter"], KeyPlan(CHOICES[0], True)),
        # Keys after the answer change nothing and answer again nothing.
        (["down", "enter", "down", "escape", "enter"], KeyPlan(CHOICES[1], False)),
        (["tab", "down", "space", "enter", "space"], KeyPlan(CHOICES[0], True)),
        (["down", "escape", "down", "enter"], None),
        # Up and Down in the system list also fill the ring they reach.
        (["tab", "down", "up", "enter"], KeyPlan(CHOICES[0], False)),
        (["tab", "right", "enter"], KeyPlan(CHOICES[0], True)),
        (["tab", "down", "space", "up", "space", "enter"], KeyPlan(CHOICES[0], False)),
    ],
    ids=[
        "key list",
        "key list twice",
        "system list",
        "both lists",
        "enter in the system list",
        "keys after enter",
        "space after enter",
        "keys after escape",
        "down then up in the system list",
        "right in the system list",
        "space after down and after up",
    ],
)
async def test_enter_starts_with_what_the_keys_before_it_reached(
    tmp_path: Path, keys: list[str], answer: KeyPlan | None
) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    results: list[KeyPlan | None] = []
    async with app.run_test() as pilot:
        app.push_screen(KeySetup(GARDEN, CHOICES, None), results.append)
        await wait_for(pilot, lambda: showing(app, KeySetup))
        await pilot.pause()
        for key in keys:
            app.post_message(events.Key(key, CHARACTERS.get(key)))
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.pause()
    assert results == [answer]


async def test_the_system_list_ends_with_the_ring_the_keys_reached(
    tmp_path: Path,
) -> None:
    path = tmp_path / "machines.toml"
    text = format_machines((GARDEN,))
    path.write_text(text, encoding="utf-8")
    app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
    results: list[KeyPlan | None] = []
    async with app.run_test() as pilot:
        app.push_screen(KeySetup(GARDEN, CHOICES, None), results.append)
        await wait_for(pilot, lambda: showing(app, KeySetup))
        await pilot.pause()
        rings = list(app.screen.query(RadioButton))
        for key in ["tab", "down", "space", "up", "space", "enter"]:
            app.post_message(events.Key(key, CHARACTERS.get(key)))
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.pause()
        filled = [(ring.id, ring.value) for ring in rings]
    assert results == [KeyPlan(CHOICES[0], False)]
    assert filled == [("system-posix", True), ("system-windows", False)]
