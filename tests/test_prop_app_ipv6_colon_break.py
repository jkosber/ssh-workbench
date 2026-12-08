"""Property: an IPv6 address too wide for its row breaks after a colon, never
before one, so no row of it starts with a colon the way a port's row does.
Rows join back to the target and none is wider than the row (7 cells or more).
"""

from hypothesis import given
from hypothesis import strategies as st
from textual.content import Content

from ssh_workbench.app import wrap_target

users = st.one_of(st.none(), st.from_regex(r"[a-z][a-z0-9_-]{0,15}", fullmatch=True))
ports = st.one_of(st.none(), st.integers(1, 65535))


@given(
    user=users,
    address=st.ip_addresses(v=6).map(str),
    port=ports,
    width=st.integers(7, 60),
)
def test_an_ipv6_row_starts_with_a_colon_only_for_the_port(
    user: str | None, address: str, port: int | None, width: int
) -> None:
    head = f"{user}@" if user else ""
    host_at = len(head)
    port_at = None
    text = head + address
    if port is not None:
        text = f"{head}[{address}]"
        port_at = len(text)
        text = f"{text}:{port}"
    lines = wrap_target(text, width, host_at, port_at)
    assert "".join(lines) == text
    assert all(Content(line).cell_length <= width for line in lines)
    starts = [sum(len(line) for line in lines[:index]) for index in range(len(lines))]
    for start, line in zip(starts, lines, strict=True):
        if start and line.startswith(":"):
            # The port's row, or a row that starts where the address itself
            # starts with a colon, as `::1` does after a user's `@`.
            assert start in (port_at, host_at), (start, lines)
