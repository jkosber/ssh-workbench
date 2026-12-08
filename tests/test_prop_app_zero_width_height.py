"""Property: the connect value has no height at no width, whatever direct
target it shows, and at least one row at any width of 1 or more.
"""

from hypothesis import given, settings
from hypothesis import strategies as st
from textual.content import Content
from textual.geometry import Size

from ssh_workbench.app import DIRECT, ConnectValue

label = st.from_regex(r"[a-z0-9]([a-z0-9-]{0,10}[a-z0-9])?", fullmatch=True)
addresses = st.one_of(
    st.lists(label, min_size=1, max_size=5).map(".".join),
    st.ip_addresses().map(str),
)
users = st.one_of(st.none(), st.from_regex(r"[a-z][a-z0-9_-]{0,15}", fullmatch=True))
ports = st.one_of(st.none(), st.integers(1, 65535))


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=50 if GATE else settings.default.max_examples)
@given(user=users, address=addresses, port=ports, width=st.integers(0, 80))
def test_no_width_is_no_height(
    user: str | None, address: str, port: int | None, width: int
) -> None:
    head = f"{user}@" if user else ""
    target = head + address
    port_at = None
    if port is not None:
        target = head + (f"[{address}]" if ":" in address else address)
        port_at = len(target)
        target = f"{target}:{port}"
    widget = ConnectValue(markup=False)
    widget.show(
        Content(f"{DIRECT}{target}"),
        (len(DIRECT), len(DIRECT) + len(target), len(head), port_at),
    )
    size = Size(80, 24)
    height = widget.get_content_height(size, size, width)
    assert (height == 0) == (width == 0), (width, height)
