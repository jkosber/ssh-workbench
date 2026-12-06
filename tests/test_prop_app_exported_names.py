"""Property: Workbench's own exported Host entries never count as the user's
Host names. For any user Host names, any exported machines and any way the
user's config includes the generated file, an alias machine is flagged as not
in the SSH config exactly when the user's own config lacks its alias. Headless
app, fictional machines, temporary SSH folders, a fake checker."""

import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.widgets import Static

from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine, format_machines
from ssh_workbench.exports import EXPORT_NAME, format_exports
from ssh_workbench.status import AliasTarget

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

NAMES = ("box", "relay", "studio", "lab-2", "vault.home")
MARK = "(not in your SSH config)"


class OfflineChecker:
    def resolve_alias(self, alias: str) -> AliasTarget | None:
        return AliasTarget("192.0.2.10", 22, proxied=False, user="dev")

    def port_open(self, host: str, port: int) -> bool:
        return False


@st.composite
def layouts(draw: st.DrawFn) -> tuple[list[str], list[str], list[str], str]:
    exported = draw(st.lists(st.sampled_from(NAMES), min_size=1, unique=True))
    users = draw(st.lists(st.sampled_from(NAMES), unique=True))
    # At least one exported name the user's config does not define.
    users = [name for name in users if name != exported[0]]
    aliases = draw(st.lists(st.sampled_from(NAMES), max_size=1, unique=True))
    aliases = [exported[0], *(name for name in aliases if name != exported[0])]
    include = draw(
        st.sampled_from(
            [
                "Include ssh-workbench.config",
                "Include *.config",
                "Include=ssh-workbench.config other.config",
                'Include "{folder}/ssh-workbench.config"',
                "Include ~/ssh/ssh-workbench.config",
            ]
        )
    )
    return exported, users, aliases, include


@settings(max_examples=2, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(layouts())
async def test_only_the_users_own_host_names_count(
    layout: tuple[list[str], list[str], list[str], str],
) -> None:
    exported, users, aliases, include = layout
    alias_machines = tuple(
        Machine(f"use{index}", f"Use {index}", alias=alias)
        for index, alias in enumerate(aliases)
    )
    direct = tuple(
        Machine(
            f"x{index}-{name}",
            name,
            addresses=(f"192.0.2.{60 + index}",),
            export_alias=True,
        )
        for index, name in enumerate(exported)
    )
    with tempfile.TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as mp:
        root = Path(temporary)
        folder = root / "ssh"
        folder.mkdir()
        mp.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
        hosts = "".join(f"Host {name}\n    HostName 192.0.2.10\n" for name in users)
        (folder / "config").write_text(
            include.format(folder=folder) + "\n" + hosts, encoding="utf-8"
        )
        machines = alias_machines + direct
        path = root / "machines.toml"
        text = format_machines(machines)
        path.write_text(text, encoding="utf-8")
        # The generated file holds Host blocks named like each exported name.
        generated = format_exports(direct, path)
        for index, name in enumerate(exported):
            generated = generated.replace(f"Host x{index}-{name}\n", f"Host {name}\n")
        (folder / EXPORT_NAME).write_text(generated, encoding="utf-8")

        app = SSHWorkbenchApp(
            machines, config_path=path, file_text=text, checker=OfflineChecker()
        )
        async with app.run_test() as pilot:
            await wait_for(pilot, lambda: app._host_names is not None)
            assert app._host_names == frozenset(users)
            for position, alias in enumerate(aliases):
                if position:
                    await pilot.press("down")
                target = app.query_one("#machine-connect", Static)
                await wait_for(pilot, lambda: alias in str(target.content))
                await pilot.pause()
                assert (MARK in str(target.content)) is (alias not in users), alias
