"""Property: the animation tick moves only the Checking spinner; every other
symbol keeps its frame, whatever the states and the number of ticks."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine
from ssh_workbench.status import State

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_external_actions")]

MACHINES = tuple(
    Machine(f"m{index}", f"Machine {index}", addresses=(f"192.0.2.{index + 1}",))
    for index in range(8)
)


# The gate caps the examples to keep the suite fast; any other profile,
# --hypothesis-profile=explore among them, draws its own count.
GATE = settings.get_current_profile_name() == "gate"


async def test_only_the_checking_spinner_moves() -> None:
    # No checker: no round runs, so only this test sets the symbols' states.
    app = SSHWorkbenchApp(MACHINES)
    app.animation_level = "full"
    async with app.run_test():
        widgets = list(app.query(StatusSymbol))
        assert len(widgets) == len(MACHINES)

        @settings(max_examples=30 if GATE else settings.default.max_examples)
        @given(
            st.lists(
                st.sampled_from(list(State)),
                min_size=len(widgets),
                max_size=len(widgets),
            ),
            st.integers(1, 6),
        )
        def ticks_move_only_checking(states: list[State], ticks: int) -> None:
            for widget, state in zip(widgets, states, strict=True):
                widget.state = state
            before = [widget.frame for widget in widgets]
            for _ in range(ticks):
                app._tick_animation()
            for widget, state, frame in zip(widgets, states, before, strict=True):
                if state is State.CHECKING:
                    assert widget.frame == app._frame
                else:
                    # A still symbol is not redrawn on every tick.
                    assert widget.frame == frame, (state, frame, widget.frame)

        ticks_move_only_checking()
