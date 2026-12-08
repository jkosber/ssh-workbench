"""Invariants of the list and details view in app.py, for every input.

The wrapping helpers keep every character, stay within their width and break
only where their docstrings say; the details always show the highlighted
machine; a rebuild after a save or an outside change keeps the right machine
selected; the header summary and the footer follow their rules at any width.
"""

import ipaddress
import re
import tempfile
from math import ceil
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from support import showing, wait_for
from textual.content import Content
from textual.widgets import ListView, Static

from ssh_workbench.app import (
    DIRECT,
    SUMMARY_ORDER,
    TARGET_BREAKS,
    URL_BREAKS,
    ConnectValue,
    KeyFooter,
    SSHWorkbenchApp,
    details_width,
    link_lines,
    wrap_target,
    wrap_url,
)
from ssh_workbench.config import Link, Machine, format_machines, parse_machines
from ssh_workbench.display import display_text
from ssh_workbench.forms import ConfirmDelete
from ssh_workbench.status import MachineStatus, State

# Slow tests draw few examples in the gate, which keeps every test here within
# six seconds together, and many under --hypothesis-profile=explore. The
# headless app takes about a second per example.
EXPLORE = settings.default.max_examples >= 1000


def draws(gate: int, explore: int) -> settings:
    return settings(max_examples=explore if EXPLORE else gate)


# Characters whose cells add up: Content(text).cell_length is the sum of each
# character's cells. A variation selector breaks that, and wrap_url keeps
# within the width only text whose cells add up, so it is left out here.
ADDITIVE = "ab09:/?&#.-=_~%@[]東京é\u0301"
URL_TEXT = st.text(alphabet=ADDITIVE, max_size=60)
SCHEMES = st.from_regex(r"[A-Za-z][A-Za-z0-9+.-]{0,6}", fullmatch=True)
NAME_TEXT = st.text(alphabet="ab Z09-東é", min_size=1, max_size=30).filter(
    lambda name: not name.startswith(" ")
)


def cells(text: str) -> int:
    return Content(text).cell_length


def starts(lines: list[str]) -> list[int]:
    """The index in the joined text where each line starts."""
    found, index = [], 0
    for line in lines:
        found.append(index)
        index += len(line)
    return found


def widest_fit(text: str, start: int, width: int) -> int:
    """The end of the widest prefix of text[start:] within width cells, one
    character at least."""
    end, used = start + 1, cells(text[start])
    while end < len(text) and used + cells(text[end]) <= width:
        used += cells(text[end])
        end += 1
    return end


def scheme_slashes(text: str) -> set[int]:
    head, separator, _ = text.partition("://")
    if separator and re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", head):
        return {len(head) + 1, len(head) + 2}
    return set()


# wrap_url ---------------------------------------------------------------


@given(URL_TEXT, st.integers(-3, 70))
def test_wrap_url_keeps_every_character_within_the_width(text: str, width: int) -> None:
    lines = wrap_url(text, width)
    assert "".join(lines) == text
    assert all(cells(line) <= max(width, 2) for line in lines)
    # Only the empty text gives an empty line.
    assert all(lines) or lines == [""]


@given(URL_TEXT, st.integers(2, 70))
def test_wrap_url_breaks_where_its_docstring_says(text: str, width: int) -> None:
    """A line too wide ends before the last /?&# in reach, else the last . or -,
    else at the width; never before a leading scheme's slash by choice."""
    lines = wrap_url(text, width)
    kept = scheme_slashes(text)
    for start, line in zip(starts(lines), lines[:-1]):
        end = start + len(line)
        fit = widest_fit(text, start, width)
        reach = [i for i in range(start + 1, fit + 1) if i not in kept]
        first = [i for i in reach if text[i] in URL_BREAKS[0]]
        second = [i for i in reach if text[i] in URL_BREAKS[1]]
        expected = first[-1] if first else second[-1] if second else fit
        assert end == expected, (text, width, lines)


@given(SCHEMES, URL_TEXT, st.integers(0, 30))
def test_a_schemes_slashes_start_no_line_from_its_length_plus_3(
    scheme: str, rest: str, extra: int
) -> None:
    """wrap_url's docstring: from a width of the scheme's length plus 3,
    which holds a leading scheme:// whole, its two slashes never start a
    line."""
    text = f"{scheme}://{rest}"
    lines = wrap_url(text, len(scheme) + 3 + extra)
    assert not {len(scheme) + 1, len(scheme) + 2} & set(starts(lines))


def test_a_schemes_slashes_at_its_length_plus_3() -> None:
    assert wrap_url("https://example.com", 8) == ["https://", "example", ".com"]


# wrap_target ------------------------------------------------------------

USERS = st.one_of(
    st.none(), st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,12}", fullmatch=True)
)
HOSTS = st.from_regex(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,8}[A-Za-z0-9])?(?:\.[A-Za-z][A-Za-z0-9-]{0,6}){0,3}",
    fullmatch=True,
)
ADDRESSES = st.one_of(HOSTS, st.ip_addresses().map(str))
PORTS = st.one_of(st.none(), st.integers(1, 65535))


# One app, never run, for the methods that build the details' text.
VIEW = SSHWorkbenchApp()


def direct_target(
    user: str | None, address: str, port: int | None
) -> tuple[str, int, int | None]:
    machine = Machine("box", "Box", user=user, addresses=(address,), port=port)
    return VIEW._direct_target(machine)


@draws(50, 1000)
@given(USERS, ADDRESSES, PORTS, st.integers(1, 60))
def test_wrap_target_keeps_the_port_whole_and_breaks_at_the_at(
    user: str | None, address: str, port: int | None, width: int
) -> None:
    """For the targets the details build: every character kept within the
    width; the port's colon and digits share one row whenever a row can hold
    them; a row never runs across the @ unless it ends at the port; every
    break is at the port, the @, a . or -, after a colon or at the width."""
    text, host_at, port_at = direct_target(user, address, port)
    lines = wrap_target(text, width, host_at, port_at)
    assert "".join(lines) == text
    assert all(cells(line) <= max(width, 2) for line in lines)
    bounds = starts(lines)
    if port_at is not None and width >= len(text) - port_at:
        # The port ends the text, so whole means inside the last row.
        assert bounds[-1] <= port_at
    for start, line in zip(bounds, lines[:-1]):
        end = start + len(line)
        if start < host_at < end:
            assert end == port_at
        assert (
            end in (port_at, host_at, widest_fit(text, start, max(width, 2)))
            or text[end] in TARGET_BREAKS
            or (text[end - 1] == ":" and text[end] != ":")
        ), (text, width, lines)


@draws(50, 1000)
@given(
    st.ip_addresses(v=6).map(str),
    st.sampled_from([None, "admin"]),
    st.sampled_from([None, 2222]),
)
def test_no_ipv6_row_starts_with_a_colon_from_seven_cells(
    address: str, user: str | None, port: int | None
) -> None:
    """Only the port's own row may start with a colon, at every width from 7.
    An address that itself starts with a colon, unbracketed, is left out: no
    break can keep its colon off the start of a row."""
    assume(port is not None or not address.startswith(":"))
    text, host_at, port_at = direct_target(user, address, port)
    for width in range(7, len(text) + 1):
        lines = wrap_target(text, width, host_at, port_at)
        colons = [
            start
            for start, line in zip(starts(lines), lines)
            if line.startswith(":") and start != port_at
        ]
        assert colons == [], (text, width, lines)


# The connect value ------------------------------------------------------


@draws(50, 1000)
@given(USERS, ADDRESSES, PORTS, st.booleans())
def test_the_drawn_connect_value_is_its_one_line_text(
    user: str | None, address: str, port: int | None, exported: bool
) -> None:
    """_show_connect's offsets point at _connect_text's target, so drawing at
    any width only inserts line breaks: no character is lost, moved or added."""
    machine = Machine(
        "box", "Box", user=user, addresses=(address,), port=port, export_alias=exported
    )
    text, host_at, port_at = VIEW._direct_target(machine)
    shown = VIEW._connect_text(machine)
    start, end = len(DIRECT), len(DIRECT) + len(text)
    assert shown.plain[start:end] == text
    assert shown.plain[:start] == DIRECT
    assert (host_at > 0) is (user is not None)
    if user is not None:
        assert text[:host_at] == f"{user}@"
    if port is None:
        assert port_at is None
    else:
        assert text[port_at:] == f":{port}"
        assert text[host_at:port_at] in (address, f"[{address}]")
    value = ConnectValue()
    value.show(shown, (start, end, host_at, port_at))
    for width in range(1, len(shown.plain) + 2):
        assert value._drawn(width).plain.replace("\n", "") == shown.plain


# Links ------------------------------------------------------------------

LINKS = st.lists(
    st.builds(Link, NAME_TEXT, URL_TEXT.filter(lambda url: url != "")),
    min_size=1,
    max_size=4,
)


def drop_cells(text: str, count: int) -> str:
    """text without its first count cells, which must end on a character."""
    used = 0
    for index, character in enumerate(text):
        if used == count:
            return text[index:]
        used += cells(character)
    assert used == count, (text, count)
    return ""


@draws(50, 1000)
@given(LINKS, st.integers(4, 90))
def test_stacked_links_stay_within_the_width_and_keep_each_url(
    links: list[Link], width: int
) -> None:
    lines = [line.plain for line in link_lines(links, width, stacked=True)]
    assert all(cells(line) <= width for line in lines)
    urls: list[str] = []
    for line in lines:
        if line.startswith("  "):
            urls[-1] += line[2:]
        else:
            urls.append("")
    assert urls == [display_text(link.url) for link in links]


@draws(50, 1000)
@given(LINKS, st.integers(26, 120))
def test_side_by_side_links_line_up_and_keep_each_url(
    links: list[Link], width: int
) -> None:
    """Each URL starts in the same column, 4 cells past the widest name (at
    most 20), every line within the width, and the pieces join to the URL."""
    column = min(20, max(cells(display_text(link.name)) for link in links))
    lines = [line.plain for line in link_lines(links, width, stacked=False)]
    assert all(cells(line) <= width for line in lines)
    urls: list[str] = []
    indent = " " * (column + 4)
    for line in lines:
        if line.startswith(indent):
            urls[-1] += line[len(indent) :]
        else:
            assert line.startswith("  ") and line[2] != " "
            urls.append(drop_cells(line, column + 4))
    assert urls == [display_text(link.url) for link in links]


# Layout rules -------------------------------------------------------------


def test_details_stack_exactly_under_48_and_from_60_to_78() -> None:
    """docs/architecture.md: the details stack on screens under 48 columns and
    from 60 to 78. scripts/proofs/app_view.py extends this past 2000."""
    for width in range(2001):
        list_width = width - details_width(width)
        assert (details_width(width) < 48) is (width < 48 or 60 <= width <= 78)
        if width < 60:
            assert list_width == 0
        else:
            assert 24 <= list_width <= (80 if width >= 130 else 56)
            assert list_width <= width // 2


def test_the_footer_takes_one_to_three_rows() -> None:
    """At most nine keys show (docs/architecture.md); at any width they take
    one to three rows of the footer grid."""
    for keys in range(1, 10):
        for width in range(301):
            columns = KeyFooter.columns_for(width, keys)
            assert columns >= 1
            assert 1 <= ceil(keys / columns) <= 3


# The header summary -------------------------------------------------------

STATES = st.lists(st.sampled_from(list(State)), min_size=1, max_size=12)


def summary(states: list[State], width: int) -> str:
    VIEW.machines = tuple(
        Machine(f"m{i}", f"M{i}", alias=f"m{i}-host") for i in range(len(states))
    )
    VIEW._statuses = {f"m{i}": MachineStatus(s) for i, s in enumerate(states)}
    return VIEW._summary(width).plain


def check_summary(states: list[State], width: int, plain: str) -> None:
    """The summary fits beside the title or is the compact form, and whatever
    it names is the most urgent states present, in order, with exact counts."""
    count = len(states)
    room = width - len("SSH Workbench") - 4
    present = [state for state in SUMMARY_ORDER if state in states]
    label = f"{count} machine{'' if count == 1 else 's'}"
    if len(set(states)) == 1 and states[0] in (State.ONLINE, State.NOT_CHECKED):
        phrase = "all online" if states[0] is State.ONLINE else "not checked"
        assert plain in (f"{label} · {phrase}", label, str(count))
        assert plain == str(count) or cells(plain) <= room
        return
    symbols = f"{count} ·" + "".join(
        f" {state.symbol}{states.count(state)}" for state in present
    )
    if plain == symbols:
        # Only when the count and the first entry do not fit.
        if present:
            most = present[0]
            first = f"{label} · {most.symbol} {states.count(most)} {most.word}"
            assert cells(first) > room
        return
    assert cells(plain) <= room
    label_shown, *entries = plain.split(" · ")
    assert label_shown == label
    assert entries, plain
    assert entries == [
        f"{state.symbol} {states.count(state)} {state.word}"
        for state in present[: len(entries)]
    ]


@given(STATES, st.integers(0, 120))
def test_the_summary_fits_or_falls_back_and_names_the_most_urgent(
    states: list[State], width: int
) -> None:
    check_summary(states, width, summary(states, width))


# Selection ------------------------------------------------------------------

POOL = tuple(
    Machine(f"fictional-{n}", f"Fictional {n}", alias=f"fictional-{n}-host")
    for n in range(8)
)


def agree(app: SSHWorkbenchApp, expected: int) -> bool:
    """The list highlights row expected, and the details, the position label
    and the index C and E act on all name that same machine."""
    machine_list = app.query("#machine-list")
    if not machine_list or app._rebuilding:
        return False
    index = machine_list.first(ListView).index
    return (
        index == expected
        and str(app.query_one("#details-id", Static).content) == app.machines[index].id
        and str(app.query_one("#list-position", Static).content)
        == f"{index + 1}/{len(app.machines)}"
        and app._selected_index() == index
    )


# The keys that move the selection: Textual 8.2.8's ListView binds only up,
# down and enter, so Home, End and the page keys scroll without moving it.
MOVES = {
    "up": lambda index, count: max(index - 1, 0),
    "down": lambda index, count: min(index + 1, count - 1),
}


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions", "no_app_connections")
@draws(1, 150)
@given(
    st.integers(1, len(POOL)),
    st.lists(st.sampled_from(sorted(MOVES)), max_size=20),
    st.sampled_from([(80, 24), (40, 16), (130, 30)]),
)
async def test_the_details_always_show_the_highlighted_machine(
    count: int, keys: list[str], size: tuple[int, int]
) -> None:
    app = SSHWorkbenchApp(POOL[:count])
    async with app.run_test(size=size) as pilot:
        await wait_for(pilot, lambda: agree(app, 0))
        index = 0
        for key in keys:
            index = MOVES[key](index, count)
            await pilot.press(key)
            await wait_for(pilot, lambda: agree(app, index))


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions", "no_app_connections")
@draws(1, 150)
@given(st.data())
async def test_a_rebuild_keeps_the_right_machine_selected(data: st.DataObject) -> None:
    """X on row i, answered Y: with the file unchanged the machine goes and
    the next one (or the new last) is selected; when the file changed outside
    Workbench, nothing is deleted, the list reloads and the same machine stays
    selected, or the first row when it is gone."""
    count = data.draw(st.integers(2, 6), "count")
    original = list(POOL[:count])
    selected = data.draw(st.integers(0, count - 1), "selected")
    outside = data.draw(
        st.one_of(
            st.none(),
            st.lists(st.sampled_from(POOL), min_size=1, max_size=6, unique=True).filter(
                lambda machines: machines != original
            ),
        ),
        "outside",
    )
    with tempfile.TemporaryDirectory(prefix="ssh-workbench-inv-") as folder:
        path = Path(folder) / "machines.toml"
        text = format_machines(original)
        path.write_text(text, encoding="utf-8")
        app = SSHWorkbenchApp(parse_machines(text), config_path=path, file_text=text)
        # Where a rebuild would put the selection; the start needs no keys.
        app._initial_index = selected
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_for(pilot, lambda: agree(app, selected))
            old_list = app.query_one("#machine-list", ListView)
            await pilot.press("x")
            await wait_for(pilot, lambda: showing(app, ConfirmDelete))
            if outside is not None:
                path.write_text(format_machines(outside), encoding="utf-8")
            await pilot.press("y")
            await wait_for(
                pilot,
                lambda: (
                    app._machine_list() not in (None, old_list) and not app._rebuilding
                ),
            )
            if outside is None:
                remaining = original[:selected] + original[selected + 1 :]
                expected = min(selected, len(remaining) - 1)
            else:
                remaining = outside
                ids = [machine.id for machine in outside]
                gone = original[selected].id not in ids
                expected = 0 if gone else ids.index(original[selected].id)
            assert list(app.machines) == remaining
            assert parse_machines(path.read_text(encoding="utf-8")) == remaining
            await wait_for(pilot, lambda: agree(app, expected))


def test_scheme_slashes_helper_matches_the_code() -> None:
    # The helper above reads a scheme as wrap_url does.
    assert scheme_slashes("https://x") == {6, 7}
    assert scheme_slashes("1http://x") == set()
    assert ipaddress.ip_address("2001:db8::1")
