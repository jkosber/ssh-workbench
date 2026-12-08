"""port_open says offline for any host name, the IDNA codec's rejects included.

OpenSSH accepts a HostName with an empty label or a label of 64 or more
characters, and `ssh -G` prints it. Python's lookup encodes the name with the
IDNA codec first and raises UnicodeError, not OSError. For every such name, at
any port, the check is offline with no connection attempt; for any host text
at all, when nothing answers, the check says offline and never raises. The real
`create_connection` and lookup run, with AI_NUMERICHOST added so no name
reaches a resolver, and every connection attempt is refused locally.
"""

import socket
import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import Machine
from ssh_workbench.status import (
    AliasTarget,
    MachineStatus,
    State,
    StatusChecker,
    check_machine,
    port_open,
)

REAL_CREATE_CONNECTION = socket.create_connection
REAL_GETADDRINFO = socket.getaddrinfo
LAB = Machine("lab", "Lab", alias="lab-host")

# Letters nameprep keeps one for one, so a label's length is what it encodes to.
LABEL_CHARACTERS = string.ascii_letters + string.digits + "-äöüéñ"
LABELS = st.text(LABEL_CHARACTERS, min_size=1, max_size=20)
LONG_LABELS = st.text(LABEL_CHARACTERS, min_size=64, max_size=80)
PORTS = st.integers(min_value=1, max_value=65535)


@st.composite
def rejected_hosts(draw: st.DrawFn) -> str:
    """A name with an empty label before its end, or a label of 64 or more."""
    labels = draw(st.lists(LABELS, min_size=0, max_size=4))
    if draw(st.booleans()):
        # An empty label anywhere but last; a trailing dot alone is valid.
        labels.insert(draw(st.integers(0, len(labels))), "")
        if labels[-1] == "":
            labels.append(draw(LABELS) if draw(st.booleans()) else "")
            if labels == ["", ""]:
                labels = [""]
    else:
        labels.insert(draw(st.integers(0, len(labels))), draw(LONG_LABELS))
    host = ".".join(labels) or "."
    return host + "." if draw(st.booleans()) else host


class Network:
    def __init__(self, mp: pytest.MonkeyPatch) -> None:
        self.failed_lookups: list[tuple[str, type[Exception]]] = []
        self.connections: list[object] = []
        mp.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
        mp.setattr(socket, "getaddrinfo", self.numeric_only)
        mp.setattr(socket.socket, "connect", self.refused)
        mp.setattr(socket.socket, "connect_ex", self.refused)

    def numeric_only(self, host, port, family=0, socktype=0, proto=0, flags=0):
        try:
            return REAL_GETADDRINFO(
                host, port, family, socktype, proto, flags | socket.AI_NUMERICHOST
            )
        except Exception as error:
            self.failed_lookups.append((host, type(error)))
            raise

    def refused(self, *arguments: object) -> None:
        # Installed bound, so the socket method receives only the address.
        self.connections.append(arguments[-1])
        raise ConnectionRefusedError()


@given(host=rejected_hosts(), port=PORTS)
def test_host_the_idna_codec_rejects_is_offline_without_a_connection(
    host: str, port: int
) -> None:
    with pytest.MonkeyPatch.context() as mp:
        network = Network(mp)
        reached = port_open(host, port)

    assert reached is False
    assert len(network.failed_lookups) == 1
    assert network.failed_lookups[0][0] == host
    assert issubclass(network.failed_lookups[0][1], UnicodeError)
    assert network.connections == []


@given(host=st.one_of(rejected_hosts(), st.text(min_size=1)), port=PORTS)
def test_alias_check_is_offline_for_any_host_nothing_answers(
    host: str, port: int
) -> None:
    with pytest.MonkeyPatch.context() as mp:
        Network(mp)
        status = check_machine(
            LAB, AliasTarget(host, port, proxied=False), StatusChecker().port_open
        )

    assert status == MachineStatus(State.OFFLINE)
