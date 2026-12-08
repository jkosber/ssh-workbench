"""An alias machine leaves user, port and key to its own SSH config.

The loader never builds an alias machine with a user, port or key, and SSH
launch revalidates every machine: a record that has one anyway is refused,
because silently dropping the value would hide that it is not used. Fictional
values only.
"""

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import ssh
from ssh_workbench.config import Machine

INVALID_MACHINE = (
    "Invalid machine settings. Check its ID, user, addresses, port and key."
)
ALIAS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,15}", fullmatch=True)
EXTRAS = st.fixed_dictionaries(
    {},
    optional={
        "user": st.one_of(
            st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,8}", fullmatch=True),
            st.text(max_size=4),
        ),
        "port": st.one_of(st.integers(1, 65535), st.integers()),
        "key": st.one_of(
            st.sampled_from(["~/.ssh/id_fictional", "/keys/id_fictional"]),
            st.text(max_size=4),
        ),
    },
).filter(bool)


@given(alias=ALIAS, extras=EXTRAS)
def test_an_alias_machine_with_a_direct_field_is_refused(
    alias: str, extras: dict[str, object]
) -> None:
    machine = Machine("fictional", "Fictional", alias=alias, **extras)
    try:
        arguments = ssh.ssh_arguments(machine)
    except ssh.SSHLaunchError as error:
        assert str(error) == INVALID_MACHINE
    else:
        raise AssertionError(f"launched with {arguments}")


@given(alias=ALIAS)
def test_a_plain_alias_machine_launches_its_alias(alias: str) -> None:
    machine = Machine("fictional", "Fictional", alias=alias)
    assert ssh.ssh_arguments(machine) == ["--", alias]
