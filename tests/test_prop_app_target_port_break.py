"""Property: a direct machine's connect value, drawn in a row too narrow for
its target, keeps the port whole: the last row ends with the whole `:port`.
Drawn rows join back to the value and none is wider than the row.

Each example aims the row's width at a column inside the port, where a plain
fold would split it; whatever width the layout gives, the rows are checked.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.content import Content
from textual.geometry import Size
from textual.widgets import Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine

pytestmark = [pytest.mark.usefixtures("no_external_actions", "no_app_connections")]

label = st.from_regex(r"[a-z0-9][a-z0-9-]{0,6}[a-z0-9]", fullmatch=True)
host_names = st.lists(label, min_size=2, max_size=4).map(".".join)
addresses = st.one_of(
    host_names, st.ip_addresses(v=4).map(str), st.ip_addresses(v=6).map(str)
)
users = st.one_of(st.none(), st.from_regex(r"[a-z][a-z0-9_-]{0,11}", fullmatch=True))
# The narrow layout is 3 cells wider than the value; others are corrected for.
MARGIN = 3
NARROWEST = 11


def target_text(user: str | None, address: str, port: int) -> tuple[str, int]:
    """The drawn target and the index of its port's colon."""
    shown = f"[{address}]" if ":" in address else address
    head = f"{user}@{shown}" if user else shown
    return f"{head}:{port}", len(head)


def shown_rows(widget: Static) -> list[str]:
    """The widget's rows as the screen draws them."""
    return [
        "".join(segment.text for segment in widget.render_line(y)).rstrip()
        for y in range(widget.size.height)
    ]


def settled(app: SSHWorkbenchApp, widget: Static, text: str, width: int) -> bool:
    """The screen has the width and the value is laid out for its own width."""
    if app.size.width != width or str(widget.content) != f"direct · {text}":
        return False
    if widget.size.width < 1:
        return False
    size = Size(widget.size.width, 100)
    return widget.size.height == widget.get_content_height(size, size, size.width)


def check(widget: Static, text: str, port: int) -> None:
    rows = shown_rows(widget)
    assert all(Content(row).cell_length <= widget.size.width for row in rows)
    assert "".join(rows).replace(" ", "") == f"direct·{text}"
    assert rows[-1].endswith(f":{port}"), (widget.size.width, rows)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(
    user=users,
    address=addresses,
    port=st.integers(1, 65535),
    into=st.integers(1, 5),
)
@pytest.mark.asyncio
async def test_a_wide_direct_target_keeps_its_port_whole(
    user: str | None, address: str, port: int, into: int
) -> None:
    machine = Machine("box", "Box", user=user, addresses=(address,), port=port)
    text, port_at = target_text(user, address, port)
    # A row this wide ends inside the port unless something breaks before it.
    aim = max(NARROWEST, port_at + min(into, len(str(port))))
    screen = aim + MARGIN
    app = SSHWorkbenchApp([machine])
    async with app.run_test(size=(screen, 40)) as pilot:
        widget = app.query_one("#machine-connect", Static)
        for attempt in range(3):
            if attempt:
                screen = max(NARROWEST + MARGIN, screen + aim - widget.size.width)
                await pilot.resize_terminal(screen, 40)
            await wait_for(pilot, lambda: settled(app, widget, text, screen))
            await pilot.pause()
            check(widget, text, port)
            if widget.size.width == aim:
                break
