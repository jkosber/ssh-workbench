"""Every footer key fits, with a spare column, at any terminal of 60 columns
or more.

The footer's labels must fit the narrowest side-by-side layout: Textual
leaves the bottom-right cell empty on Windows and Windows Terminal cut the
last column at 60x20. For any width from 60 columns, any height and any
machines (with or without links, direct or alias), once the footer is laid
out every key lies inside the screen and ends before its last column.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets._footer import FooterKey

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Link, Machine

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

# The first has links: the browser opens on it, so the link key is live.
POOL = (
    Machine(
        "garden",
        "Garden",
        addresses=("192.0.2.10",),
        links=(Link("Repository", "https://example.com/garden.git"),),
    ),
    Machine("studio", "Studio", user="studio", addresses=("192.0.2.40",), port=2222),
    Machine(
        "docs",
        "Docs",
        addresses=("2001:db8::7",),
        links=(
            Link("Docs", "https://example.com/docs"),
            Link("Status", "https://status.example/"),
        ),
    ),
    Machine("lab", "Lab", addresses=("lab.example", "198.51.100.3")),
)


class FakeChecker:
    """Answers at once; nothing touches the network."""

    def resolve_alias(self, alias: str) -> None:
        return None

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def laid_out(app: SSHWorkbenchApp, width: int, height: int) -> bool:
    keys = list(app.query(FooterKey))
    return (
        tuple(app.size) == (width, height)
        and bool(keys)
        and all(key.region.width for key in keys)
    )


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@pytest.mark.asyncio
@settings(max_examples=3 if GATE else settings.default.max_examples)
@given(
    width=st.integers(60, 200),
    height=st.integers(16, 60),
    machines=st.lists(
        st.sampled_from(POOL), min_size=1, max_size=4, unique_by=lambda m: m.id
    ).map(tuple),
    checker=st.booleans(),
)
async def test_footer_keys_end_before_the_last_column(
    width: int, height: int, machines: tuple[Machine, ...], checker: bool
) -> None:
    app = SSHWorkbenchApp(machines, checker=FakeChecker() if checker else None)
    async with app.run_test(size=(width, height)) as pilot:
        await wait_for(pilot, lambda: laid_out(app, width, height))
        actions = {key.action for key in app.query(FooterKey)}
        assert {"connect", "open_link", "quit"} <= actions
        for key in app.query(FooterKey):
            region = key.region
            assert app.screen.region.contains_region(region), (key.action, region)
            assert region.right <= width - 1, (key.action, region)
