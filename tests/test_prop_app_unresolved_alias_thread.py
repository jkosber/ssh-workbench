"""Property: a round that does not resolve starts a check thread only for a
direct machine or an alias ssh -G has answered for; an unresolved alias waits
for R at once, without a thread."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench import app as app_module
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import Machine
from ssh_workbench.status import AliasTarget, MachineStatus, State

pytestmark = [pytest.mark.usefixtures("no_external_actions")]

ALIASES = ("alpha-host", "beta-host", "gamma-host", "delta-host")
WAITS = MachineStatus(State.UNKNOWN, reason="press R to resolve this alias")


class Checker:
    def resolve_alias(self, alias: str) -> AliasTarget | None:
        raise AssertionError("a round that does not resolve ran ssh -G")

    def port_open(self, host: str, port: int) -> bool:
        raise AssertionError("no check runs in this test")


machines = st.lists(st.one_of(st.none(), st.sampled_from(ALIASES)), max_size=6).map(
    lambda aliases: tuple(
        Machine(f"m{index}", f"Machine {index}", alias=alias)
        if alias
        else Machine(f"m{index}", f"Machine {index}", addresses=("192.0.2.50",))
        for index, alias in enumerate(aliases)
    )
)
answers = st.dictionaries(
    st.sampled_from(ALIASES),
    st.one_of(
        st.none(),
        st.builds(AliasTarget, st.just("192.0.2.10"), st.just(22), st.booleans()),
    ),
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


@settings(max_examples=50 if GATE else settings.default.max_examples)
@given(machines, answers)
def test_an_unresolved_alias_starts_no_thread(machines, targets) -> None:
    started: list[str] = []

    class RecordingThread:
        def __init__(self, target, args=(), daemon=None) -> None:
            self.args = args

        def start(self) -> None:
            # _check's second argument is the machine.
            started.append(self.args[1].id)

    app = SSHWorkbenchApp(machines, checker=Checker())
    app._targets.update(targets)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "Thread", RecordingThread)
        for machine in machines:
            assert app._start_check(machine, resolve=False)
    answered = [m.id for m in machines if m.alias is None or m.alias in targets]
    assert started == answered
    for machine in machines:
        if machine.id in answered:
            assert machine.id in app._checking
        else:
            assert machine.id not in app._checking
            assert app._statuses[machine.id] == WAITS
