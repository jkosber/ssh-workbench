"""The browser's widgets: the status symbol and the other parts of a machine
row, the compact footer, the result line, the key panel and the panes that
hold the list and the details.
"""

from enum import StrEnum

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Footer, HelpPanel, KeyPanel, Markdown, Static
from textual.widgets._footer import FooterKey
from textual.widgets._key_panel import BindingsTable

from ssh_workbench.status import State

SPINNER = "▖▘▝▗"


class StatusSymbol(Widget):
    """A machine's status symbol. Each state has its own shape; color and
    motion are only added on top. Not a `Static`, so the name stays the row's
    only one."""

    DEFAULT_CSS = """
    StatusSymbol {
        width: 2;
        height: 1;
    }
    """

    state: reactive[State] = reactive(State.NOT_CHECKED)
    frame: reactive[int] = reactive(0)

    def __init__(self, state: State) -> None:
        super().__init__(classes=f"state-{state.name.lower()}")
        self.set_reactive(StatusSymbol.state, state)

    def watch_state(self, state: State) -> None:
        for other in State:
            self.set_class(other is state, f"state-{other.name.lower()}")

    def render(self) -> Content:
        if self.state is State.CHECKING:
            return Content(SPINNER[self.frame % len(SPINNER)])
        return Content(self.state.symbol)


class RowMarker(Widget):
    """The selection marker in column 0 of a list row, shown on the highlighted
    row. Not a `Static`, so the name stays the row's only one. The marker and
    the band, not the bold name, show the selection: bold never carries meaning
    on its own, because Windows Terminal draws bold as bright by default."""

    def render(self) -> Content:
        return Content("▌")


class RowTarget(Widget):
    """Where a machine connects, shown in its list row on wide terminals. Not a
    `Static`, so the name stays the row's only one."""

    DEFAULT_CSS = """
    RowTarget {
        display: none;
        width: auto;
        max-width: 50%;
        height: 1;
        padding-left: 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    """

    # A status check can change the text; the auto width follows it.
    target: reactive[str] = reactive("", layout=True)

    def __init__(self, target: str) -> None:
        super().__init__(classes="row-target")
        self.set_reactive(RowTarget.target, target)

    def render(self) -> Content:
        return Content(self.target)


class RowUser(Widget):
    """A direct machine's user, shown in its list row from 130 columns. Not a
    `Static`, so the name stays the row's only one."""

    def __init__(self, user: str) -> None:
        super().__init__(classes="row-user")
        self.user = user

    def render(self) -> Content:
        return Content(self.user)


class KeyFooter(Footer):
    """The compact footer: a grid of keys whose column count follows the
    terminal width, so every key stays on screen, on one to three rows."""

    DEFAULT_CSS = """
    KeyFooter {
        layout: grid;
        grid-columns: auto;
        grid-gutter: 0 2;
        height: auto;
        padding: 0 1;
    }
    KeyFooter.-compact FooterKey {
        margin-right: 0;
    }
    """

    @staticmethod
    def columns_for(width: int, keys: int) -> int:
        """Grid columns for `keys` keys on a terminal `width` columns wide."""
        if width >= 80:
            return keys
        if width >= 45:
            return 5
        return 3

    def compose(self) -> ComposeResult:
        yield from super().compose()
        # Footer has just set one grid column per key.
        self.styles.grid_size_columns = self.columns_for(
            self.app.size.width, self.styles.grid_size_columns
        )

    def on_resize(self) -> None:
        if keys := len(self.query(FooterKey)):
            self.styles.grid_size_columns = self.columns_for(self.app.size.width, keys)


class Glyph(StrEnum):
    """The mark before each result."""

    SUCCESS = "●"
    FAILURE = "×"
    OPENED = "›"
    OTHER = "·"


GLYPH_STYLES: dict[Glyph, str] = {
    Glyph.SUCCESS: "$success",
    Glyph.FAILURE: "$error",
    Glyph.OPENED: "$success",
    Glyph.OTHER: "$text-muted",
}


class ResultSlot(Static):
    """One result: a glyph, then the message as literal text, wrapped to the
    slot's width and cut with an ellipsis after its last allowed row.
    Hidden until set."""

    DEFAULT_CSS = """
    ResultSlot {
        display: none;
        height: auto;
        text-wrap: nowrap;
    }
    """

    def __init__(self, *, id: str) -> None:
        super().__init__(id=id, markup=False)
        self._message = ""
        self._glyph = Glyph.OTHER

    @property
    def message(self) -> str:
        """The text without the glyph; empty when unset."""
        return self._message

    @property
    def glyph(self) -> Glyph:
        return self._glyph

    def set(self, message: str, glyph: Glyph) -> None:
        self._message = message
        self._glyph = glyph
        self.display = True
        self.update(Content.assemble((glyph, GLYPH_STYLES[glyph]), " ", message))

    def _cap(self) -> int:
        """Rows this slot may take. Alone, the newest takes the whole line: 3
        rows, 2 when short. Above the older one it takes a row less, and the
        older one takes 1."""
        if not self.has_class("-newest"):
            return 1
        rows = 2 if self.screen.has_class("-short") else 3
        older = any(
            isinstance(slot, ResultSlot) and slot.message for slot in self.siblings
        )
        return rows - 1 if older else rows

    def render(self) -> Content:
        width = self.size.width
        # Textual renders at width 0 first, and Content.wrap(0) raises.
        if width <= 0 or not self._message:
            return Content("")
        text = Content.assemble(
            (self._glyph, GLYPH_STYLES[self._glyph]), " ", self._message
        )
        lines = text.wrap(width)
        cap = self._cap()
        if len(lines) > cap:
            # The wrap drops the spaces where it broke the lines.
            cut = Content(" ").join(lines[cap - 1 :])
            lines = [*lines[: cap - 1], cut.truncate(width, ellipsis=True)]
        return Content("\n").join(lines)


class ResultLine(Vertical):
    """The last connection result and the last link result, newest first:
    a link result that arrives during an SSH session never erases its exit
    status. One blank row until something happens."""

    def compose(self) -> ComposeResult:
        yield ResultSlot(id="connection-status")
        yield ResultSlot(id="link-status")

    @property
    def connection(self) -> ResultSlot:
        """Connections, key setup, saves, deletes, U and Include answers."""
        return self.query_one("#connection-status", ResultSlot)

    @property
    def link(self) -> ResultSlot:
        return self.query_one("#link-status", ResultSlot)

    def show(self, slot: ResultSlot, message: str, glyph: Glyph) -> None:
        """Show `message` in `slot`, which becomes the newest, at the top."""
        for other in self.query(ResultSlot):
            other.set_class(other is slot, "-newest")
        self.move_child(slot, before=0)
        slot.set(message, glyph)
        self.refresh_slots()

    def refresh_slots(self) -> None:
        """Wrap and cut both slots again: their rows depend on the width, the
        screen's height class and which one is newest."""
        for slot in self.query(ResultSlot):
            slot.refresh(layout=True)


# The keys the key panel lists before Workbench's own, with Textual's
# descriptions in lowercase. Textual's other keys are left out, so these five
# show without scrolling in the smallest panel.
NAVIGATION_KEYS = ("up", "down", "tab", "pageup", "pagedown")


class KeyTable(BindingsTable):
    """The key panel's rows: the navigation keys, then Workbench's own keys
    as the footer shows them, in `BINDINGS` order with the first key of each
    action ("c connect"). Descriptions lowercase; plain text, without markup."""

    def render(self) -> Content:
        active = self.screen.active_bindings
        display = self.app.get_key_display
        navigation = [
            (display(active[key].binding), active[key].binding.description.lower())
            for key in NAVIGATION_KEYS
            if key in active
        ]
        # Like the footer, skip hidden bindings (ctrl+q, which Textual's App
        # binds first) and keep each action's first key.
        actions: dict[str, Binding] = {}
        for node, binding, _, _ in active.values():
            if node is self.app and binding.show and not binding.system:
                actions.setdefault(binding.action, binding)
        workbench = [
            (display(binding), binding.description.lower())
            for binding in actions.values()
        ]
        width = max(
            (Content(keys).cell_length for keys, _ in navigation + workbench),
            default=0,
        )
        key_style = self.get_visual_style("bindings-table--key")
        description_style = self.get_visual_style("bindings-table--description")
        lines: list[Content] = []
        for section in (navigation, workbench):
            # A blank row above each section, as in Textual's own table.
            lines.append(Content())
            lines.extend(
                Content.assemble(
                    " " * (width - Content(keys).cell_length),
                    (keys, key_style),
                    " ",
                    (description, description_style),
                )
                for keys, description in section
            )
        return Content("\n").join(lines)


class KeyList(KeyPanel):
    """Textual's key panel, listing `KeyTable`'s rows."""

    def compose(self) -> ComposeResult:
        yield KeyTable(shrink=True, expand=False)


class KeyHelp(HelpPanel):
    """Textual's help panel with `KeyList` in place of its key panel. It mounts
    in `#panes` on its own layer: on the screen, Textual's split shrank the
    footer or, overlaid, covered its right end."""

    def compose(self) -> ComposeResult:
        yield Markdown(id="widget-help")
        yield KeyList(id="keys-help")


class MachinePanes(Vertical):
    """The browser panes. A save rebuilds them in place: `App.recompose` would
    rebuild whichever screen is active, which can be an open form."""

    def compose(self) -> ComposeResult:
        yield from self.app.compose_panes()

    def on_mount(self) -> None:
        self.cap_list()

    def on_resize(self) -> None:
        # The screen's breakpoint classes are already updated here.
        self.cap_list()
        # A height-only resize changes no width in the result line, so it
        # gets no resize of its own, yet the height class sets its rows.
        self.app.result.refresh_slots()

    def cap_list(self) -> None:
        """Stacked, the list and its two-row label take at most 40% of the
        screen. A ListView of auto height never scrolls, and CSS cannot take
        the label row off a fraction of the screen, so the cap is set here."""
        # None on the empty screen, which has no list to cap.
        machine_list = self.app._machine_list()
        if machine_list is None:
            return
        machine_list.styles.max_height = (
            max(1, int(0.4 * self.screen.size.height) - 2)
            if self.screen.has_class("-narrow")
            else None
        )
