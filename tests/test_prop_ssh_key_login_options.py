"""Key setup's two SSH runs override what an alias's own config could change.

The install runs a fixed remote command, so it must turn off any RemoteCommand
the alias's config sets (SSH refuses both at once). The login test must not
ride a shared connection the install left open, which would skip
authentication, and must not run a RemoteCommand either. Options given on the
command line win over the SSH config, so each must come before the `--`.
Machines, addresses and commands are drawn; nothing runs.
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import (
    Machine,
    is_valid_address,
    is_valid_key_path,
)

MACHINE_IDS = st.from_regex(r"[a-z0-9]{1,8}(?:-[a-z0-9]{1,8}){0,2}", fullmatch=True)
ALIASES = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,15}", fullmatch=True)
USERS = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,15}", fullmatch=True)
HOSTNAMES = st.from_regex(
    r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,8}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9_-]{0,8}[A-Za-z0-9])?){0,3}",
    fullmatch=True,
)
ADDRESSES = st.one_of(st.ip_addresses().map(str), HOSTNAMES).filter(is_valid_address)
KEY_PARTS = st.lists(
    st.from_regex(r"[A-Za-z0-9 ._-]{1,10}", fullmatch=True), min_size=1, max_size=3
)
KEYS = st.one_of(
    st.tuples(st.sampled_from(["~/", "~\\"]), KEY_PARTS).map(
        lambda drawn: drawn[0] + "/".join(drawn[1])
    ),
    KEY_PARTS.map(lambda parts: "/fictional/" + "/".join(parts)),
    KEY_PARTS.map(lambda parts: "C:\\Fictional\\" + "\\".join(parts)),
).filter(is_valid_key_path)
DIRECT = st.builds(
    Machine,
    id=MACHINE_IDS,
    name=st.just("Fictional"),
    user=st.none() | USERS,
    addresses=st.lists(ADDRESSES, min_size=1, max_size=3, unique=True).map(tuple),
    port=st.none() | st.integers(1, 65535),
    key=st.none() | KEYS,
)
ALIAS = st.builds(Machine, id=MACHINE_IDS, name=st.just("Fictional"), alias=ALIASES)


@st.composite
def machine_and_address(draw) -> tuple[Machine, str | None]:
    machine = draw(DIRECT | ALIAS)
    if machine.alias is not None:
        return machine, None
    return machine, draw(st.none() | st.sampled_from(machine.addresses))


def split(arguments: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """The options before the first `--` as (flag, value) pairs, and the rest."""
    end = arguments.index("--")
    head = arguments[:end]
    assert len(head) % 2 == 0, head
    return list(zip(head[0::2], head[1::2], strict=True)), arguments[end + 1 :]


def settings_of(options: list[tuple[str, str]]) -> dict[str, list[str]]:
    """Each -o keyword, case-folded as SSH reads it, with every value given."""
    found: dict[str, list[str]] = {}
    for flag, value in options:
        if flag == "-o":
            keyword, _, setting = value.partition("=")
            found.setdefault(keyword.lower(), []).append(setting)
    return found


def destination(machine: Machine, address: str | None) -> str:
    if machine.alias is not None:
        return machine.alias
    return machine.addresses[0] if address is None else address


@settings(max_examples=40)
@given(machine_and_address(), st.text(min_size=1, max_size=40))
def test_the_install_turns_off_the_aliases_remote_command(
    drawn: tuple[Machine, str | None], command: str
) -> None:
    machine, address = drawn

    options, rest = split(ssh.install_arguments(machine, address, command))

    assert settings_of(options).get("remotecommand") == ["none"]
    assert rest == [destination(machine, address), command]
    # The key is not installed yet, so it is never offered.
    assert "-i" not in [flag for flag, _ in options]


@settings(max_examples=40)
@given(machine_and_address())
def test_the_login_test_uses_a_fresh_key_only_connection(
    drawn: tuple[Machine, str | None],
) -> None:
    machine, address = drawn

    options, rest = split(ssh.login_test_arguments(machine, address))
    found = settings_of(options)

    assert found.get("controlpath") == ["none"]
    assert found.get("remotecommand") == ["none"]
    assert found.get("preferredauthentications") == ["publickey"]
    assert found.get("passwordauthentication") == ["no"]
    assert found.get("kbdinteractiveauthentication") == ["no"]
    # SSH may still ask for the key's passphrase.
    assert "batchmode" not in found
    assert rest == [destination(machine, address), "exit"]
    # The machine's own options are all still there, ahead of the destination.
    own, _ = split(ssh.ssh_arguments(machine, address))
    assert all(pair in options for pair in own)
    if machine.key is not None:
        assert ("-i", ssh.key_argument(machine.key)) in options
