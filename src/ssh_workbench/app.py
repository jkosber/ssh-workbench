"""Machine selection, literal details, editing and explicit SSH and link actions."""

import platform
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from threading import Event, Thread

from textual import events
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.css.query import NoMatches
from textual.geometry import Size
from textual.message import Message
from textual.reactive import reactive
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import (
    Footer,
    HelpPanel,
    KeyPanel,
    ListItem,
    ListView,
    Markdown,
    OptionList,
    Static,
)
from textual.widgets._footer import FooterKey
from textual.widgets._key_panel import BindingsTable
from textual.widgets.option_list import Option

from ssh_workbench.aliases import (
    AliasMemory,
    Review,
    format_state,
    load_state,
    review,
    save_state,
    state_path,
)
from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    read_machines,
)
from ssh_workbench.display import display_lines as _display_lines
from ssh_workbench.display import display_text as _display_text
from ssh_workbench.exports import (
    BACKUP_NAME,
    EXPORT_NAME,
    INCLUDE_LINE,
    ExportError,
    add_include,
    include_present,
    write_exports,
)
from ssh_workbench.forms import (
    ConfirmDelete,
    ConfirmInclude,
    KeyChoice,
    KeyPlan,
    KeySetup,
    MachineForm,
    WorkbenchModal,
    hint_row,
    marked,
)
from ssh_workbench.keys import (
    KeySetupError,
    identity_paths,
    key_setting,
    keygen_arguments,
    new_key_path,
    posix_install_command,
    public_key_files,
    read_public_key,
    windows_install_command,
)
from ssh_workbench.links import LinkResult, open_link
from ssh_workbench.ssh import (
    SSHLaunchError,
    ctrl_c_count,
    find_ssh,
    install_arguments,
    interrupted,
    key_argument,
    launch_ssh,
    login_test_arguments,
    run_native,
    ssh_handoff,
)
from ssh_workbench.sshconfig import host_names, ssh_folder, ssh_folder_override
from ssh_workbench.status import (
    AliasTarget,
    MachineStatus,
    State,
    StatusChecker,
    check_machine,
)
from ssh_workbench.store import (
    FileChangedError,
    SaveError,
    backup_path,
    save_machines,
)

# Seconds between status rounds; the timer never runs ssh -G.
STATUS_INTERVAL = 30.0
ANIMATION_TICK = 0.2
# Seconds before keys held after Ctrl+S in the form are let go when Ctrl+S
# never comes back up; it comes back within milliseconds otherwise.
KEY_HOLD_LIMIT = 1.0
SPINNER = "▖▘▝▗"
_NO_HANDOFF = "Cannot hand off this terminal. Run SSH Workbench in a local terminal."

# Workbench's own colors; Textual derives every shade from these. The look
# comes only from Textual's theme, CSS and breakpoints: no second UI library.
# pixel (pixelgui.com), considered in Task 20, is a TypeScript toolkit that
# runs on Windows only through WSL.
WORKBENCH_THEME = Theme(
    name="workbench",
    primary="#4FC1E9",
    secondary="#7AA2F7",
    accent="#F2B25C",
    warning="#E5C07B",
    error="#F18087",
    success="#7FD48C",
    foreground="#D8DEE9",
    background="#10141B",
    surface="#161B24",
    panel="#1E2531",
    dark=True,
    variables={
        "border": "#4FC1E9",
        "border-blurred": "#2C3646",
        # The pane divider and the rules under the label rows: 3:1 against
        # the background and the surface. The focused pane's rule is the accent.
        "divider": "#5A6B85",
        "divider-focus": "#4FC1E9",
        "footer-key-foreground": "#4FC1E9",
        "footer-background": "#161B24",
        "footer-description-foreground": "#AAB0BA",
        "block-cursor-background": "#1D3A50",
        "block-cursor-foreground": "#F2F6FA",
        "block-cursor-text-style": "bold",
        "block-cursor-blurred-background": "#1F2A38",
        "block-cursor-blurred-foreground": "#D8DEE9",
        "block-cursor-blurred-text-style": "none",
        # Solid, so every pair can be measured: Textual's own "auto 60%" is
        # only resolved against a background while drawing.
        "text-muted": "#AAB0BA",
    },
)
# Each state's colors, (symbol, word), as theme variables. Offline and not
# checked share the muted color; their symbols tell them apart. Offline is
# grey, not red: in a homelab a machine is often off on purpose, and red
# should mean something to fix.
STATE_COLORS: dict[State, tuple[str, str]] = {
    State.ONLINE: ("$success", "$text-success"),
    State.OFFLINE: ("$text-muted", "$text-muted"),
    State.CHECKING: ("$secondary", "$text-secondary"),
    State.UNKNOWN: ("$warning", "$text-warning"),
    State.NOT_CHECKED: ("$text-muted", "$text-muted"),
    State.NOT_FOUND: ("$error", "$text-error"),
}
# The states the header names, most urgent first. Not checked means status
# checks are off, so it is left out.
SUMMARY_ORDER = (
    State.NOT_FOUND,
    State.UNKNOWN,
    State.OFFLINE,
    State.CHECKING,
    State.ONLINE,
)


def state_css() -> str:
    """The color rules for each state's list symbol and details status."""
    return "".join(
        f"""
    StatusSymbol.state-{state.name.lower()} {{
        color: {symbol};
    }}
    #machine-status.state-{state.name.lower()} {{
        color: {word};
    }}"""
        for state, (symbol, word) in STATE_COLORS.items()
    )


@dataclass
class StatusFinished(Message):
    round: int
    machine_id: str
    status: MachineStatus
    # Set when this check ran ssh -G for the alias.
    alias: str | None
    target: AliasTarget | None


@dataclass
class KeyTargetResolved(Message):
    """What `ssh -G` said about an alias when K was pressed."""

    # Which K lookup this answers; an earlier one's answer opens nothing.
    lookup: int
    target: AliasTarget | None


@dataclass
class AliasesReviewed(Message):
    # The startup or R round that started the review. R waits for every
    # review, so it is the latest such round; a save may have started a newer
    # round since, and the review still applies.
    round: int
    # The literal Host names read for this review.
    names: tuple[str, ...]
    # None when the review failed; the round then checks every alias that is
    # not already missing.
    review: Review | None
    # After a failed review, the aliases the saved state lists as missing.
    known_missing: tuple[str, ...] = ()
    # After a failed review, the saved state it loaded, if any.
    memory: AliasMemory | None = None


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


@dataclass(frozen=True)
class LinkRequest:
    machine: Machine
    link: Link
    position: int


@dataclass
class LinkFinished(Message):
    request: LinkRequest
    result: LinkResult


def link_prompt(name: str, url: str, width: int | None, on: bool) -> Content:
    """A link option: its name, with the selection marker when `on`, over its
    URL indented three cells. With a `width`, the URL wraps by `wrap_url` so no
    line is wider than that. `name` and `url` are display text already."""
    pieces = [url] if width is None else wrap_url(url, max(width - 3, 2))
    return Content("\n").join(
        [
            marked(name, on),
            *(Content.styled("   " + piece, "$text-muted") for piece in pieces),
        ]
    )


class LinkOptions(OptionList):
    """A machine's links, each a name over its URL, rebuilt for the list's width."""

    # OptionList's own Enter delivers its choice as a later message, which a
    # key typed after Enter could overtake; the picker chooses at once instead.
    BINDINGS = [Binding("enter", "screen.choose", "Open", show=False)]

    def __init__(self, links: Sequence[Link], id: str | None = None) -> None:
        self._links = [
            (_display_text(link.name), _display_text(link.url)) for link in links
        ]
        self._built_width: int | None = None
        super().__init__(*self._build(None, None), id=id)

    def _build(self, width: int | None, highlighted: int | None) -> list[Option]:
        return [
            Option(link_prompt(name, url, width, index == highlighted))
            for index, (name, url) in enumerate(self._links)
        ]

    def get_content_width(self, container: Size, viewport: Size) -> int:
        # The unwrapped width, so wrapping never feeds back into the frame's
        # width, and one column for the scrollbar.
        return 1 + max(
            (
                max(Content(name).cell_length + 1, Content(url).cell_length + 3)
                for name, url in self._links
            ),
            default=0,
        )

    def on_resize(self) -> None:
        # Built one column narrower than the list: the scrollbar narrows the
        # region without a resize, and Textual would rewrap a URL piece to
        # column 0.
        width = self.size.width - 1
        if width > 0 and width != self._built_width:
            self._built_width = width
            keep = self.highlighted
            self.set_options(self._build(width, keep))
            self.highlighted = keep

    def mark(self, old: int | None, new: int | None) -> None:
        """Move the selection marker from option `old` to option `new`."""
        for index in (old, new):
            if index is not None and index < len(self._links):
                name, url = self._links[index]
                self.replace_option_prompt_at_index(
                    index, link_prompt(name, url, self._built_width, index == new)
                )


class LinkPicker(WorkbenchModal[Link | None]):
    """Choose one of a machine's links; Escape cancels without opening anything."""

    # A modal screen hides the app's bindings, so Q and Ctrl+Q are repeated here.
    # Enter and Escape are not priority bindings: those run when the app reads
    # the key, before a move read just ahead of them has reached the list. Keys
    # reach these bindings in the order they arrive, and the first answer wins.
    BINDINGS = [
        Binding("enter", "choose", "Open"),
        Binding("escape", "cancel", "Cancel"),
        Binding("q,Q", "app.quit", "Quit"),
        Binding("ctrl+q", "app.quit", "Quit", show=False),
    ]
    # Docked rows add nothing to the frame's auto width: the 24-cell hint row
    # needs 28 with the border and padding.
    # The machine name and the hint row stay; only the list scrolls.
    DEFAULT_CSS = """
    #link-picker {
        min-width: 28;
    }
    #link-machine {
        dock: top;
    }
    #link-picker > .hint {
        dock: bottom;
    }
    #link-options {
        border: none;
        padding: 0;
        scrollbar-size-vertical: 1;
        height: auto;
        width: auto;
        max-width: 100%;
    }
    """

    def __init__(self, machine: Machine) -> None:
        super().__init__()
        self.machine = machine
        self._answered = False
        self._marked: int | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="link-picker", classes="frame") as picker:
            picker.border_title = "Open a link"
            yield Static(
                _display_text(self.machine.name), id="link-machine", markup=False
            )
            yield LinkOptions(self.machine.links, id="link-options")
            yield Static(
                hint_row([("enter", "open"), ("esc", "cancel")]), classes="hint"
            )

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = 0
        options.focus()

    def on_option_list_option_highlighted(
        self, event: OptionList.OptionHighlighted
    ) -> None:
        self.query_one(LinkOptions).mark(self._marked, event.option_index)
        self._marked = event.option_index

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._close(self.machine.links[event.option_index])

    def action_choose(self) -> None:
        index = self.query_one(OptionList).highlighted
        if index is not None:
            self._close(self.machine.links[index])

    def action_cancel(self) -> None:
        self._close(None)

    def _close(self, link: Link | None) -> None:
        # One console read can deliver several keys before the pop happens; a
        # second dismissal would pop the browser screen itself.
        if not self._answered:
            self._answered = True
            self.dismiss(link)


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


# What a direct machine's `connect` value starts with.
DIRECT = "direct · "

# A URL too wide for its column breaks before one of the first set, or, with
# none of those in reach, before one of the second.
URL_BREAKS = ("/?&#", ".-")


def _wrap_at(text: str, width: int, cut: Callable[[int, int], int | None]) -> list[str]:
    """`text` in lines of at most `width` cells (2 at least) that join back
    to it. Cells are counted per character, so this holds for text whose cell
    length is the sum of its characters' cells: a variation selector widens
    the character before it, and a line that holds one can be wider. While
    the rest is too wide, a line ends at `cut(start, end)`: an
    index after `start`, where the line began, and up to `end`, the index
    right after the widest prefix that fits. With None it ends at `end`."""
    width = max(width, 2)
    # Cells, never len(): wide and combining characters are not one cell.
    cells = [Content(character).cell_length for character in text]
    rest = sum(cells)
    lines: list[str] = []
    start = 0
    while rest > width:
        # At least one character fits.
        end = start + 1
        used = cells[start]
        while used + cells[end] <= width:
            used += cells[end]
            end += 1
        index = cut(start, end)
        if index is None:
            index = end
        lines.append(text[start:index])
        rest -= sum(cells[start:index])
        start = index
    lines.append(text[start:])
    return lines


def wrap_url(text: str, width: int) -> list[str]:
    """`text` in lines of at most `width` cells (2 at least) that join back
    to it, for text whose cell length is the sum of its characters' cells
    (see _wrap_at: a variation selector breaks that). While the rest is too
    wide, a line ends before the last `/`, `?`, `&` or `#` that keeps it
    within the width, else before the last `.` or `-` that does, else at
    the width. From a width of the scheme's length plus 3, which holds a
    leading `scheme://` whole, its two slashes never start a line."""
    head, separator, _ = text.partition("://")
    scheme = (
        separator
        and head.isascii()
        and head[:1].isalpha()
        and all(character.isalnum() or character in "+.-" for character in head)
    )
    kept = {len(head) + 1, len(head) + 2} if scheme else set()

    def cut(start: int, end: int) -> int | None:
        return next(
            (
                index
                for breaks in URL_BREAKS
                for index in range(end, start, -1)
                if text[index] in breaks and index not in kept
            ),
            None,
        )

    return _wrap_at(text, width, cut)


# A direct target too wide for its row breaks before one of these in its
# address, when its port's colon and its `@` are both out of reach.
TARGET_BREAKS = ".-"


def wrap_target(text: str, width: int, host_at: int, port_at: int | None) -> list[str]:
    """A direct target, `user@address:port`, in lines of at most `width`
    cells (2 at least) that join back to it. The address starts at `host_at`
    and the port's colon is at `port_at`. While the rest is too wide, a line
    ends before the port's colon, else after the `@`, else at the last place
    in the address that keeps it within the width: before a `.` or `-`, or
    after a `:` that no `:` follows. Else it ends at the width. So a port
    stays whole on any row wide enough for it, and from 7 cells no row of an
    IPv6 address starts with a colon, like a port."""
    address_end = len(text) if port_at is None else port_at

    def cut(start: int, end: int) -> int | None:
        for index in (port_at, host_at):
            if index is not None and start < index <= end:
                return index
        return next(
            (
                index
                for index in range(min(end, address_end), max(start, host_at), -1)
                if (index < address_end and text[index] in TARGET_BREAKS)
                or (text[index - 1] == ":" and text[index] != ":")
            ),
            None,
        )

    return _wrap_at(text, width, cut)


def link_lines(links: Sequence[Link], width: int, stacked: bool) -> list[Content]:
    """A machine's links in `width` cells. Side by side, each name sits in a
    column of the widest name's width, at most 20, and its URL wraps inside
    the column after it. Stacked, each name has its own line and its URL
    follows, indented two. URL lines keep within the width as far as
    wrap_url does: a URL with a variation selector can be wider."""
    if width < 1 or not links:
        return []
    shown = [(_display_text(link.name), _display_text(link.url)) for link in links]
    lines: list[Content] = []
    if stacked:
        for name, url in shown:
            lines.append(Content(name).truncate(width, ellipsis=True))
            lines.extend(Content(f"  {piece}") for piece in wrap_url(url, width - 2))
        return lines
    column = min(20, max(Content(name).cell_length for name, _ in shown))
    indent = " " * (column + 4)
    for name, url in shown:
        first, *rest = wrap_url(url, width - 4 - column)
        lines.append(
            Content.assemble(
                "  ",
                Content(name).truncate(column, ellipsis=True, pad=True),
                "  ",
                first,
            )
        )
        lines.extend(Content(f"{indent}{piece}") for piece in rest)
    return lines


def details_width(width: int) -> int:
    """The details pane's width on a screen `width` columns wide: all of it
    under 60, where the panes stack, else what the list pane's CSS width
    (40%, at least 24, at most 56, or 80 from 130 columns) leaves."""
    if width < 60:
        return width
    return width - max(24, min(80 if width >= 130 else 56, int(width * 0.4)))


class LinkBlock(Widget):
    """The selected machine's links, drawn from the widget's own width, so its
    height is right on the first frame after a selection change or a resize.
    URLs are plain text; a terminal that detects URLs itself may still make
    them clickable, which is outside the app's control."""

    links: reactive[tuple[Link, ...]] = reactive((), layout=True)
    stacked: reactive[bool] = reactive(False, layout=True)

    def render(self) -> Content:
        return Content("\n").join(link_lines(self.links, self.size.width, self.stacked))

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return len(link_lines(self.links, width, self.stacked))


class ConnectValue(Static):
    """The details' `connect` value. Its text stays one line. Drawn, a direct
    target wider than the row is cut by `wrap_target`, so no row ends inside
    the port; like `LinkBlock`, it draws from its own width."""

    _text = Content("")
    _target: tuple[int, int, int, int | None] | None = None

    def show(
        self, text: Content, target: tuple[int, int, int, int | None] | None
    ) -> None:
        """`text`, with where a direct target starts and ends in it and
        `wrap_target`'s two indexes, or None for an alias."""
        self._text = text
        self._target = target
        self.update(text)

    def _drawn(self, width: int) -> Content:
        if self._target is None:
            return self._text
        start, end, host_at, port_at = self._target
        target = self._text.plain[start:end]
        if Content(target).cell_length <= width:
            return self._text
        pieces = wrap_target(target, width, host_at, port_at)
        return Content.assemble(self._text[:start], "\n".join(pieces), self._text[end:])

    def render(self) -> Content:
        return self._drawn(self.size.width)

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        if width < 1:
            return 0
        return self._drawn(width).get_height(self.styles, width)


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


class SSHWorkbenchApp(App[None]):
    TITLE = "SSH Workbench"
    ENABLE_COMMAND_PALETTE = False
    # Screen classes for the layout: the list stacks above the details when
    # narrow, rows show their target when wide or wider, the list gains its
    # column header and user column and a higher width cap when extra wide,
    # and the result line takes at most two rows when short. The footer's
    # rows follow the width itself.
    HORIZONTAL_BREAKPOINTS = [
        (0, "-narrow"),
        (60, "-normal"),
        (100, "-wide"),
        (130, "-xwide"),
    ]
    VERTICAL_BREAKPOINTS = [(0, "-short"), (24, "-tall")]
    # Each letter is bound in both cases: with Caps Lock or Shift, Textual names
    # the key "C", which a "c" binding does not match. The footer shows the
    # first key, so the lowercase one comes first.
    BINDINGS = [
        Binding("c,C", "connect", "connect"),
        # Shown only for a machine with a rename offer, which hides connect.
        Binding("u,U", "update_alias", "update"),
        Binding("o,O", "open_link", "link"),
        Binding("a,A", "add", "add"),
        Binding("e,E", "edit", "edit"),
        Binding("x,X", "delete", "delete"),
        Binding("k,K", "key_setup", "key"),
        # "check", not "refresh": "refresh" would push the two-row footer two
        # columns past a 45-column terminal.
        Binding("r,R", "refresh", "check"),
        Binding("question_mark", "toggle_key_panel", "keys"),
        # Escape closes the key panel; a modal's own Escape runs first.
        Binding("escape", "close_key_panel", "close", show=False),
        Binding("q,Q", "quit", "quit"),
        Binding("ctrl+q", "quit", "quit", show=False),
    ]
    CSS = (
        state_css()
        + """
    #app-header {
        height: 1;
        background: $panel;
    }
    #app-title {
        width: auto;
        padding: 0 1;
        background: $primary;
        color: $background;
        text-style: bold;
    }
    #app-summary {
        width: 1fr;
        padding: 0 1;
        text-align: right;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #panes, #browser {
        height: 1fr;
    }
    #panes {
        layers: base help;
    }
    HelpPanel {
        split: initial;
        dock: right;
        layer: help;
        width: 30;
        height: 100%;
    }
    /* Textual's KeyPanel draws keys in $text-accent; keys are $primary here,
       as in the footer. */
    KeyTable > .bindings-table--key {
        color: $primary;
    }
    .pane {
        height: 1fr;
    }
    #list-pane {
        width: 40%;
        min-width: 24;
        max-width: 56;
    }
    Screen.-xwide #list-pane {
        max-width: 80;
    }
    #details-pane {
        width: 1fr;
        border-left: solid $divider;
    }
    .pane-label {
        height: 2;
        padding: 0 1;
        border-bottom: solid $divider;
    }
    .pane.-focused > .pane-label {
        border-bottom: heavy $divider-focus;
    }
    #list-pane.-focused #list-title {
        color: $primary;
    }
    #list-title {
        width: auto;
    }
    #list-position {
        width: 1fr;
        text-align: right;
        color: $text-muted;
    }
    #details-name {
        width: 1fr;
        text-style: bold;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #details-id {
        width: auto;
        max-width: 50%;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #machine-list, #machine-details {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
        scrollbar-color: $divider;
        scrollbar-background: $surface;
    }
    #machine-list ListItem {
        height: 1;
        padding: 0 1 0 0;
    }
    #machine-list ListItem Horizontal {
        height: 1;
    }
    RowMarker {
        width: 1;
        height: 1;
        color: $primary;
        visibility: hidden;
    }
    #machine-list ListItem.-highlight RowMarker {
        visibility: visible;
    }
    /* Textual makes every part of the focused selected row bold; only the
       name stays bold. */
    #machine-list:focus > ListItem.-highlight {
        text-style: none;
    }
    #machine-list:focus > ListItem.-highlight Static {
        text-style: bold;
    }
    RowUser {
        display: none;
        width: 15%;
        height: 1;
        padding-left: 1;
        color: $text-muted;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    /* The column header lines up with the rows: its lead matches the marker
       and symbol, its right padding the row's padding and the list's gutter. */
    #list-columns {
        display: none;
        height: 1;
        padding: 0 2 0 0;
        background: $surface;
        color: $text-muted;
    }
    #list-columns Static {
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #list-columns .col-lead {
        width: 3;
    }
    #list-columns .col-name {
        width: 1fr;
    }
    #list-columns .col-target {
        width: 35%;
        padding-left: 1;
    }
    #list-columns .col-user {
        width: 15%;
        padding-left: 1;
    }
    #machine-list Static {
        width: 1fr;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #machine-details {
        padding: 0 1;
        scrollbar-gutter: stable;
    }
    .field-row {
        height: auto;
    }
    .field-label {
        width: 11;
        color: $text-muted;
    }
    .field-value {
        width: 1fr;
    }
    #machine-links-row {
        margin-top: 1;
    }
    #machine-links-none {
        color: $text-muted;
    }
    LinkBlock {
        height: auto;
    }
    /* Under 48 columns of details pane; set by SSHWorkbenchApp._stack_details. */
    #machine-details.-stacked .field-row {
        layout: vertical;
    }
    #machine-details.-stacked .field-label {
        width: 1fr;
    }
    #result-line {
        height: auto;
        min-height: 1;
        max-height: 3;
        background: $surface;
        padding: 0 1;
    }
    #empty-state {
        height: 1fr;
        padding: 1 2;
        scrollbar-size-vertical: 1;
        scrollbar-color: $divider;
        scrollbar-background: $background;
    }
    #empty-state Static {
        color: $text-muted;
    }

    Screen.-narrow #browser {
        layout: vertical;
    }
    /* Stacked, the list's height is capped by MachinePanes. */
    Screen.-narrow #list-pane {
        width: 1fr;
        min-width: 0;
        max-width: 100%;
        height: auto;
    }
    Screen.-narrow #machine-list {
        height: auto;
    }
    Screen.-narrow #details-pane {
        width: 1fr;
        height: 1fr;
        border-left: none;
    }
    Screen.-wide RowTarget, Screen.-xwide RowTarget {
        display: block;
    }
    Screen.-xwide RowTarget {
        width: 35%;
    }
    Screen.-xwide RowUser, Screen.-xwide #list-columns {
        display: block;
    }
    Screen.-xwide #machine-list {
        scrollbar-gutter: stable;
    }
    Screen.-short #result-line {
        max-height: 2;
    }
    """
    )

    def __init__(
        self,
        machines: Sequence[Machine] | None = None,
        config_path: Path | None = None,
        file_text: str | None = None,
        checker: StatusChecker | None = None,
    ) -> None:
        super().__init__()
        self.register_theme(WORKBENCH_THEME)
        self.theme = WORKBENCH_THEME.name
        self.config_supplied = machines is not None
        self.config_path = config_path
        # The loaded text; a save refuses to overwrite a file that differs.
        self.file_text = file_text
        self.machines = tuple(machines or ())
        self._initial_index = 0
        # Between a save and the rebuild, the list on screen is the old one.
        self._rebuilding = False
        # Keys read after Ctrl+S in the form, until the save has run.
        self._held_keys: list[events.Key] | None = None
        self._connecting = False
        self._link_request: LinkRequest | None = None
        self._links_closed = Event()
        # Without a checker the app never checks; the CLI passes the real one.
        self.checker = checker
        self._statuses: dict[str, MachineStatus] = {}
        # The address each machine's last finished check found online; a new
        # round shows Checking but Connect keeps using this.
        self._online: dict[str, str] = {}
        # What ssh -G said for each alias at startup or the last refresh.
        self._targets: dict[str, AliasTarget | None] = {}
        self._round = 0
        self._frame = 0
        self._status_closed = Event()
        # Rename detection. The state file is loaded by the first review.
        self._computer = platform.node()
        self._memory: AliasMemory | None = None
        self._memory_loaded = False
        self._state_text: str | None = None
        # The literal Host names at the last review; None before one finished.
        self._host_names: frozenset[str] | None = None
        # Missing aliases and their rename offers, from the last review.
        self._missing: dict[str, str | None] = {}
        # Aliases this round still resolves; the state is saved when none are left.
        self._pending_aliases: set[str] = set()
        # True while a startup or R round still reviews or resolves aliases.
        self._resolving = False
        # Aliases the startup or R review is still reviewing; empty once it
        # reports.
        self._reviewing: frozenset[str] = frozenset()
        # Missing aliases a form save kept while that review ran; it would
        # otherwise mark them missing again.
        self._kept_during_review: set[str] = set()
        # Machines whose check in this round has not reported; the timer waits.
        self._checking: set[str] = set()
        # Reviews and ssh -G checks still running, from any round. R waits for
        # them, so it never starts a second set of ssh -G runs beside them.
        self._resolves_running = 0
        # The machine and new alias a first U warned about.
        self._update_armed: tuple[str, str] | None = None
        # The machine K is looking up an alias for. Anything the user does in
        # between drops the wait, and the answer then opens nothing.
        self._key_waiting: Machine | None = None
        # Numbers K's lookups, so only the latest one's answer counts.
        self._key_lookup = 0
        # Exported aliases: a problem writing Workbench's SSH config file, shown
        # after the rebuild, and whether to offer the Include line then.
        self._export_problem: str | None = None
        # A save that stood but could not replace the previous backup: a note
        # added to the save's result after the rebuild.
        self._backup_note: str | None = None
        self._include_offer = False
        self._include_declined = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="app-header"):
            yield Static(self.title, id="app-title", markup=False)
            yield Static(id="app-summary", markup=False)
        yield MachinePanes(id="panes")
        yield ResultLine(id="result-line")
        yield KeyFooter(compact=True)

    @property
    def result(self) -> ResultLine:
        return self.query_one(ResultLine)

    def _show_result(self, message: str, glyph: Glyph) -> None:
        """Show a connection, key setup, save or Include result."""
        result = self.result
        result.show(result.connection, message, glyph)

    def compose_panes(self) -> ComposeResult:
        """The list and details, or the empty screen; rebuilt after each save."""
        if self.machines:
            with Horizontal(id="browser"):
                # Each pane is a label row above its list or details. The
                # label rows are filled with the selection.
                with Vertical(id="list-pane", classes="pane"):
                    with Horizontal(id="list-label", classes="pane-label"):
                        yield Static("machines", id="list-title", markup=False)
                        yield Static(id="list-position", markup=False)
                    # Shown from 130 columns, outside the list's scroll.
                    with Horizontal(id="list-columns"):
                        yield Static(classes="col-lead")
                        for column in ("name", "target", "user"):
                            yield Static(column, classes=f"col-{column}", markup=False)
                    # A ListView, not a DataTable: DataTable has no fr columns or
                    # ellipsis, and flexible widths matter more than its header.
                    yield ListView(
                        *(
                            ListItem(
                                Horizontal(
                                    RowMarker(),
                                    StatusSymbol(self._status_of(machine).state),
                                    Static(_display_text(machine.name), markup=False),
                                    RowTarget(self._row_target(machine)),
                                    RowUser(
                                        ""
                                        if machine.alias
                                        else _display_text(machine.user or "")
                                    ),
                                )
                            )
                            for machine in self.machines
                        ),
                        initial_index=min(self._initial_index, len(self.machines) - 1),
                        id="machine-list",
                    )
                with Vertical(id="details-pane", classes="pane"):
                    with Horizontal(id="details-label", classes="pane-label"):
                        yield Static(id="details-name", markup=False)
                        yield Static(id="details-id", markup=False)
                    with VerticalScroll(id="machine-details"):
                        # A row whose value is unset is hidden. The links row
                        # holds `none` or nothing; the links follow it.
                        for field in ("status", "connect", "key", "addresses"):
                            with Horizontal(
                                id=f"machine-{field}-row", classes="field-row"
                            ):
                                yield Static(field, classes="field-label", markup=False)
                                value = ConnectValue if field == "connect" else Static
                                yield value(
                                    id=f"machine-{field}",
                                    classes="field-value",
                                    markup=False,
                                )
                        with Horizontal(id="machine-links-row", classes="field-row"):
                            yield Static("links", classes="field-label", markup=False)
                            yield Static(
                                "none",
                                id="machine-links-none",
                                classes="field-value",
                                markup=False,
                            )
                        yield LinkBlock(id="machine-links")
        else:
            # A long path can make the message taller than a short screen.
            with VerticalScroll(id="empty-state"):
                for line in self._empty_lines():
                    yield Static(line, markup=False)

    def _empty_lines(self) -> list[Content]:
        """The empty screen, one muted line each. Only the key A is styled,
        like a footer key; the path is literal and on its own line."""

        def offer(message: str) -> Content:
            return Content.assemble(message, " · ", ("a", "$primary bold"), " to add")

        path = (
            [Content(_display_text(str(self.config_path)))]
            if self.config_path is not None
            else []
        )
        restart = "restart with --config PATH · the user guide describes the format"
        if self.config_supplied:
            return [offer("no machines in this file yet"), *path]
        if path:
            return [
                offer("no machine file yet"),
                Content("workbench creates the file at:"),
                *path,
                Content(f"or {restart}"),
            ]
        return [Content("no machine file selected"), Content(restart)]

    def on_mount(self) -> None:
        # Any screen (a form, a question, the picker) and any terminal handoff
        # (C, key setup) drop K's wait. Immediate, so the wait is gone before
        # the action that opened the screen or handed off the terminal ends.
        self.screen_change_signal.subscribe(self, self._drop_key_wait, immediate=True)
        self.app_suspend_signal.subscribe(self, self._drop_key_wait, immediate=True)
        self.screen_change_signal.subscribe(self, self._release_after_form)
        self._update_summary()
        if self.machines:
            machine_list = self.query_one("#machine-list", ListView)
            machine_list.focus()
            # Marked now: the focus event reaches the app only after it has
            # bubbled up from the list, which is after the first frame.
            self._mark_pane(machine_list, True)
            self._stack_details(self.size.width)
        if self.checker is not None:
            self._start_round(resolve=True)
            self.set_interval(STATUS_INTERVAL, self._timer_round)
            self.set_interval(ANIMATION_TICK, self._tick_animation)

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        # A highlight reaches the app one parent at a time, so it can come from
        # a list a save has replaced since, or arrive after the screens are gone.
        if not self.screen_stack or event.list_view is not self._machine_list():
            return
        self._update_armed = None
        self.refresh_bindings()
        index = event.list_view.index
        # Moving to another machine drops K's wait; the list reporting the
        # same machine again does not.
        if (
            index is None
            or index >= len(self.machines)
            or self.machines[index] != self._key_waiting
        ):
            self._drop_key_wait()
        # An old list can still report a highlight while the panes rebuild.
        if index is not None and not self._rebuilding:
            self._show_position(index)
            self._show_details(index)

    def _show_position(self, index: int) -> None:
        """The list label's `2/10`."""
        self.query_one("#list-position", Static).update(
            f"{index + 1}/{len(self.machines)}"
        )

    def _machine_list(self) -> ListView | None:
        """The list, or None while the panes show the empty screen or rebuild."""
        found = self.query("#machine-list")
        return found.first(ListView) if found else None

    def _show_details(self, index: int) -> None:
        machine = self.machines[index]
        self._show_status(machine)
        self.query_one("#details-name", Static).update(_display_text(machine.name))
        self.query_one("#details-id", Static).update(_display_text(machine.id))
        self._show_connect(machine)
        self.query_one("#machine-key-row").display = bool(machine.key)
        if machine.key:
            self.query_one("#machine-key", Static).update(_display_text(machine.key))
        self.query_one("#machine-addresses-row").display = machine.alias is None
        self.query_one("#machine-addresses", Static).update(
            _display_lines(machine.addresses)
        )
        self.query_one("#machine-links-none").display = not machine.links
        links = self.query_one("#machine-links", LinkBlock)
        links.display = bool(machine.links)
        links.links = machine.links
        # Immediate, or Textual scrolls only after the next refresh, whose frame
        # would show the new machine still scrolled down.
        self.query_one("#machine-details", VerticalScroll).scroll_home(
            animate=False, immediate=True
        )

    def _status_of(self, machine: Machine) -> MachineStatus:
        default = State.NOT_CHECKED if self.checker is None else State.CHECKING
        return self._statuses.get(machine.id, MachineStatus(default))

    def _show_status(self, machine: Machine) -> None:
        """The selected machine's status in the details, colored by its state."""
        widget = self.query_one("#machine-status", Static)
        widget.update(self._status_text(machine))
        state = self._status_of(machine).state
        for other in State:
            widget.set_class(other is state, f"state-{other.name.lower()}")

    def _update_summary(self, width: int | None = None) -> None:
        found = self.query("#app-summary")
        if found:
            found.first(Static).update(self._summary(width or self.size.width))

    def _summary(self, width: int) -> Content:
        """The machine count, then each state present, most urgent first: in
        words when they fit beside the title, else as symbols."""
        count = len(self.machines)
        if not count:
            return Content("")
        label = f"{count} machine{'' if count == 1 else 's'}"
        states = [self._status_of(machine).state for machine in self.machines]
        # The words must fit beside the title, with one cell of padding on each
        # side of both.
        room = width - len(self.title) - 4
        # All online, or checks off: one muted phrase stands in for the counts.
        # When it does not fit, the count alone, in words and then as a number.
        phrases = {State.ONLINE: "all online", State.NOT_CHECKED: "not checked"}
        if len(set(states)) == 1 and states[0] in phrases:
            for words in (
                Content.assemble(label, " · ", (phrases[states[0]], "$text-muted")),
                Content(label),
            ):
                if words.cell_length <= room:
                    return words
            return Content(str(count))
        counts = [
            (state, states.count(state)) for state in SUMMARY_ORDER if state in states
        ]
        # Only the first, most urgent word takes its state's color.
        entries = [
            Content.assemble(
                (state.symbol, STATE_COLORS[state][0]),
                " ",
                (
                    f"{number} {state.word}",
                    "$text-muted" if index else STATE_COLORS[state][1],
                ),
            )
            for index, (state, number) in enumerate(counts)
        ]
        # The least urgent entries drop first.
        for shown in range(len(entries), 0, -1):
            words = Content(" · ").join([label, *entries[:shown]])
            if words.cell_length <= room:
                return words
        return Content.assemble(
            f"{count} ·",
            *(
                part
                for state, number in counts
                for part in (" ", (f"{state.symbol}{number}", STATE_COLORS[state][0]))
            ),
        )

    def on_resize(self, event: events.Resize) -> None:
        self._update_summary(event.size.width)
        self._stack_details(event.size.width)

    def _stack_details(self, width: int) -> None:
        """Under 48 columns of details pane, each label sits above its value and
        each link's URL below its name. Set from the screen width: the panes'
        own resize can still report the widths of the previous layout."""
        found = self.query("#machine-details")
        # The empty screen has no details.
        if not found:
            return
        stacked = details_width(width) < 48
        found.first().set_class(stacked, "-stacked")
        self.query_one("#machine-links", LinkBlock).stacked = stacked

    # The pane that holds the focus carries -focused, which styles its label
    # row. In 8.2.8 a `:focus-within` rule does not restyle the label on Tab.
    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        self._mark_pane(event.widget, True)

    def on_descendant_blur(self, event: events.DescendantBlur) -> None:
        self._mark_pane(event.widget, False)

    def _mark_pane(self, widget: Widget, focused: bool) -> None:
        try:
            pane = widget.query_ancestor(".pane")
        except NoMatches:
            # A form, question or picker; not a pane.
            return
        pane.set_class(focused, "-focused")

    def _connect_text(self, machine: Machine) -> Content:
        """How C connects. Direct: the user, the address the last check found
        online else the first, and the port, with an IPv6 address in brackets
        before a port. Alias: the alias; what `ssh -G` resolves is never shown."""
        if machine.alias is not None:
            alias = _display_text(machine.alias)
            # Information only: SSH may still resolve it through a pattern.
            if (
                self._host_names is not None
                and machine.alias not in self._host_names
                and machine.alias not in self._missing
            ):
                return Content.assemble(
                    f"alias · {alias}", (" (not in your SSH config)", "$text-error")
                )
            return Content(f"alias · {alias}")
        target, _, _ = self._direct_target(machine)
        if machine.export_alias:
            target = f"{target} · exported as ssh {_display_text(machine.id)}"
        return Content(f"{DIRECT}{target}")

    def _direct_target(self, machine: Machine) -> tuple[str, int, int | None]:
        """A direct machine's `user@address:port`, with `wrap_target`'s two
        indexes: where the address starts and where the port's colon is."""
        address = self._online_address(machine) or machine.addresses[0]
        target = _display_text(address)
        user = f"{_display_text(machine.user)}@" if machine.user else ""
        port_at = None
        if machine.port is not None:
            if ":" in address:
                target = f"[{target}]"
            port_at = len(user) + len(target)
            target = f"{target}:{machine.port}"
        return f"{user}{target}", len(user), port_at

    def _show_connect(self, machine: Machine) -> None:
        target = None
        if machine.alias is None:
            text, host_at, port_at = self._direct_target(machine)
            target = (len(DIRECT), len(DIRECT) + len(text), host_at, port_at)
        self.query_one("#machine-connect", ConnectValue).show(
            self._connect_text(machine), target
        )

    def _rename_offer(self, machine: Machine) -> str | None:
        return self._missing.get(machine.alias) if machine.alias is not None else None

    def _status_text(self, machine: Machine) -> Content:
        """The symbol and word in the state's color, then any detail: muted, or
        for a missing alias, its sentence in the foreground color."""
        status = self._status_of(machine)
        text = f"{status.state.symbol} {status.state.word}"
        if status.state is State.NOT_FOUND:
            offer = self._rename_offer(machine)
            if offer is None:
                sentence = (
                    ". Fix your SSH config and press R, or press E and save "
                    "to keep or change the alias."
                )
            else:
                sentence = (
                    f". Looks like {_display_text(machine.alias)} became "
                    f"{_display_text(offer)}. Press U to update."
                )
            return Content.assemble(text, (sentence, "$foreground"))
        detail = None
        if status.state is State.ONLINE:
            detail = (
                "via alias" if status.address is None else _display_text(status.address)
            )
        elif status.state is State.UNKNOWN and status.reason:
            detail = status.reason
        if detail is None:
            return Content(text)
        return Content.assemble(text, (f" · {detail}", "$text-muted"))

    def _online_address(self, machine: Machine) -> str | None:
        """The address the last finished check found online, for direct machines."""
        address = self._online.get(machine.id)
        # An edit may have removed the address since that check.
        return address if address in machine.addresses else None

    def _row_target(self, machine: Machine) -> str:
        """Where a list row says its machine connects: the alias, else the
        address the last check found online, else the first address."""
        return _display_text(
            machine.alias or self._online_address(machine) or machine.addresses[0]
        )

    def _show_row_targets(self) -> None:
        machine_list = self._machine_list()
        if machine_list is None or self._rebuilding:
            return
        for target, machine in zip(
            machine_list.query(RowTarget), self.machines, strict=False
        ):
            target.target = self._row_target(machine)

    def action_refresh(self) -> None:
        if self.check_action("refresh", ()) is True:
            self._start_round(resolve=True)

    def _timer_round(self) -> None:
        # When run_test tears the app down, Textual turns is_running False and
        # removes the screens while app timers and messages still run; a normal
        # exit stops both first. Timers and results do nothing in that window.
        if not self.is_running:
            return
        # A timer round would replace a startup or R round still resolving, or
        # a check still running, whose result would then never show.
        if self._resolving or self._checking:
            return
        if self.machines and not self._connecting and not self._rebuilding:
            self._start_round(resolve=False)

    def _start_round(self, resolve: bool) -> None:
        """Check every machine in the background; only `resolve` runs ssh -G.

        A resolving round first reviews the aliases against the SSH config, so
        an alias that vanished never reaches ssh -G or a port check. A round a
        save starts while that review or its ssh -G runs leaves those aliases
        Checking; the review or the answer checks them when it comes.
        """
        self._round += 1
        self._checking = set()
        aliases = [machine.alias for machine in self.machines if machine.alias]
        reviewing = resolve and bool(aliases)
        if resolve:
            self._resolving = reviewing
            self._reviewing = frozenset(aliases) if reviewing else frozenset()
        for machine in self.machines:
            # An alias the running review may find listed again waits for it.
            if (
                not resolve
                and machine.alias in self._missing
                and machine.alias not in self._reviewing
            ):
                self._statuses[machine.id] = MachineStatus(State.NOT_FOUND)
                continue
            self._statuses[machine.id] = MachineStatus(State.CHECKING)
            # Alias checks start once the review, or the alias's answer, is in.
            waits = reviewing or (not resolve and self._awaiting(machine.alias))
            if not (waits and machine.alias is not None):
                self._start_check(machine, resolve)
        if reviewing:
            first = self.config_path if not self._memory_loaded else None
            arguments = (self._round, aliases, self._memory, first)
            # Counted first: a review that cannot start reports at once.
            self._resolves_running += 1
            if not self._start_thread(self._review_aliases, arguments):
                self.on_aliases_reviewed(AliasesReviewed(self._round, (), None))
                return
            # The footer dims R until the review reports.
            self.refresh_bindings()
        self._show_statuses()

    def _awaiting(self, alias: str | None) -> bool:
        """Whether the startup or R review, or its ssh -G, will still answer."""
        return alias in self._reviewing or alias in self._pending_aliases

    def _check_waiting(self, alias: str) -> None:
        """Check the machines a newer round left waiting for this alias's answer."""
        for machine in self.machines:
            if (
                machine.alias == alias
                and machine.id not in self._checking
                and self._status_of(machine).state is State.CHECKING
            ):
                self._start_check(machine, resolve=False)
        self._show_statuses()

    def _start_thread(self, target: Callable[..., None], arguments: tuple) -> bool:
        # Daemon threads, like the link worker: quitting never waits for a
        # check that hangs on DNS, ssh -G or a dropped connection.
        try:
            Thread(target=target, args=arguments, daemon=True).start()
        except RuntimeError:
            return False
        return True

    def _start_check(self, machine: Machine, resolve: bool) -> bool:
        unresolved = machine.alias is not None and machine.alias not in self._targets
        if unresolved and not resolve:
            # Only startup, R and K run ssh -G; nothing to check until then.
            self._statuses[machine.id] = MachineStatus(
                State.UNKNOWN, reason="press R to resolve this alias"
            )
            return True
        target = self._targets.get(machine.alias) if machine.alias else None
        arguments = (self._round, machine, resolve, target)
        if self._start_thread(self._check, arguments):
            self._checking.add(machine.id)
            if resolve and machine.alias is not None:
                self._resolves_running += 1
            return True
        self._statuses[machine.id] = MachineStatus(
            State.UNKNOWN, reason="the check could not start"
        )
        return False

    def _review_aliases(
        self,
        round_id: int,
        aliases: list[str],
        memory: AliasMemory | None,
        machine_file: Path | None,
    ) -> None:
        if self._status_closed.is_set():
            return
        known_missing: tuple[str, ...] = ()
        try:
            if machine_file is not None:
                path = state_path(machine_file, self._computer)
                memory = load_state(path, self._computer)
            folder = ssh_folder()
            # Workbench's exported entries are not the user's Host names.
            names = (
                tuple(host_names(folder, skip=folder / EXPORT_NAME))
                if folder is not None
                else ()
            )
            result = review(memory, aliases, names, self.checker.resolve_alias)
        except Exception:
            # Without a review the round still checks the aliases not missing.
            # Those the saved state lists as missing stay so; one that vanished
            # since the last run can't be told apart and is still checked.
            names, result = (), None
            if memory is not None:
                known_missing = tuple(
                    alias for alias in aliases if alias in memory.baselines
                )
        if not self._status_closed.is_set():
            try:
                self.post_message(
                    AliasesReviewed(
                        round_id,
                        names,
                        result,
                        known_missing,
                        memory if result is None else None,
                    )
                )
            except RuntimeError:
                # The event loop may close between the guard and enqueue.
                pass

    def on_aliases_reviewed(self, message: AliasesReviewed) -> None:
        self._resolve_reported()
        if self._status_closed.is_set() or not self.is_running:
            return
        # R waits for every review and ssh -G, so this is the review of the
        # latest startup or R round, even when a save started a newer round.
        reviewed, self._reviewing = self._reviewing, frozenset()
        if message.review is not None:
            self._memory = message.review.memory
            self._memory_loaded = True
            self._host_names = frozenset(message.names)
            self._missing = message.review.missing
            self._targets.update(message.review.resolved)
        else:
            for alias in message.known_missing:
                self._missing.setdefault(alias, None)
            if self._memory is None and message.memory is not None:
                # The saved state, so a save that keeps an alias reaches it.
                self._memory = message.memory
                self._memory_loaded = True
                # As loaded: the state file is written only once it changes.
                self._state_text = format_state(message.memory, self._computer)
        for alias in self._kept_during_review:
            self._missing.pop(alias, None)
            if self._memory is not None:
                self._memory.forget(alias)
        self._kept_during_review = set()
        self._pending_aliases = set()
        for machine in self.machines:
            # An alias a save added or changed since waits for R.
            if machine.alias is None or machine.alias not in reviewed:
                continue
            if machine.alias in self._missing:
                self._statuses[machine.id] = MachineStatus(State.NOT_FOUND)
            elif self._start_check(machine, resolve=True):
                self._pending_aliases.add(machine.alias)
        if not self._pending_aliases:
            self._round_resolved()
        # A picker K opened while the review ran closes once its alias is
        # missing, as Escape would close it.
        screen = self.screen
        if isinstance(screen, KeySetup) and screen.machine.alias in self._missing:
            screen.action_cancel()
        self._show_statuses()
        self.refresh_bindings()

    def _resolve_reported(self) -> None:
        """A review or ssh -G check reported, from this round or an older one."""
        self._resolves_running -= 1
        if (
            not self._resolves_running
            and self.is_running
            and not self._status_closed.is_set()
        ):
            # R is offered again.
            self.refresh_bindings()

    def _round_resolved(self) -> None:
        """Every alias of this startup or R round has reported."""
        self._resolving = False
        self._write_state()

    def _forget_alias(self, alias: str) -> None:
        """The user saved a machine with this alias, listed or not."""
        del self._missing[alias]
        if self._reviewing:
            # The review running now still counts it missing.
            self._kept_during_review.add(alias)
        if self._memory is not None:
            self._memory.forget(alias)
        self._write_state()

    def _write_state(self) -> None:
        """Save what the review and ssh -G found, next to an existing machine file."""
        if self._memory is None or self.config_path is None or self.file_text is None:
            return
        # The machine file may have been deleted outside Workbench since.
        if not self.config_path.is_file():
            return
        text = format_state(self._memory, self._computer)
        if text == self._state_text:
            return
        try:
            save_state(state_path(self.config_path, self._computer), text)
        except OSError:
            # The state is a cache; losing it only loses rename offers.
            return
        self._state_text = text

    def _check(
        self,
        round_id: int,
        machine: Machine,
        resolve: bool,
        target: AliasTarget | None,
    ) -> None:
        if self._status_closed.is_set():
            return
        resolved = resolve and machine.alias is not None
        try:
            if resolved:
                target = self.checker.resolve_alias(machine.alias)
            status = check_machine(machine, target, self.checker.port_open)
        except Exception:
            # Never let a background failure print a traceback into the TUI.
            status = MachineStatus(State.UNKNOWN, reason="the check failed")
        if not self._status_closed.is_set():
            try:
                self.post_message(
                    StatusFinished(
                        round_id,
                        machine.id,
                        status,
                        machine.alias if resolved else None,
                        target if resolved else None,
                    )
                )
            except RuntimeError:
                # The event loop may close between the guard and enqueue.
                pass

    def on_status_finished(self, message: StatusFinished) -> None:
        if message.alias is not None:
            self._resolve_reported()
        if self._status_closed.is_set() or not self.is_running:
            return
        if message.alias is not None:
            # Kept even when a save started a newer round since: R waits for
            # every ssh -G, so the answer is from the latest startup or R round.
            self._targets[message.alias] = message.target
            if message.target is not None and self._memory is not None:
                self._memory.remember(message.alias, message.target)
            if message.alias in self._pending_aliases:
                self._pending_aliases.discard(message.alias)
                if not self._pending_aliases:
                    self._round_resolved()
        if message.round != self._round:
            # The status itself belongs to the older round.
            if message.alias is not None:
                self._check_waiting(message.alias)
            return
        self._checking.discard(message.machine_id)
        if message.machine_id in {machine.id for machine in self.machines}:
            self._statuses[message.machine_id] = message.status
            if message.status.state is State.ONLINE and message.status.address:
                self._online[message.machine_id] = message.status.address
            else:
                self._online.pop(message.machine_id, None)
            self._show_statuses()

    def _show_statuses(self) -> None:
        self._update_summary()
        machine_list = self._machine_list()
        if machine_list is None or self._rebuilding:
            return
        for symbol, machine in zip(
            machine_list.query(StatusSymbol), self.machines, strict=False
        ):
            symbol.state = self._status_of(machine).state
        self._show_row_targets()
        index = machine_list.index
        if index is not None and index < len(self.machines):
            machine = self.machines[index]
            self._show_status(machine)
            # A review changes whether the alias is marked, a check which
            # address connects.
            self._show_connect(machine)

    def _tick_animation(self) -> None:
        if self.animation_level == "none" or not self.is_running:
            return
        self._frame += 1
        for symbol in self.query(StatusSymbol):
            # Only the spinner moves.
            if symbol.state is State.CHECKING:
                symbol.frame = self._frame

    def _browsing(self) -> bool:
        """True when the browser screen is active, current and not connecting."""
        return (
            not self._connecting
            and not self._rebuilding
            and len(self.screen_stack) == 1
        )

    def _selected_index(self) -> int | None:
        machine_list = self._machine_list()
        if not self._browsing() or not self.machines or machine_list is None:
            return None
        return machine_list.index

    async def on_event(self, event: events.Event) -> None:
        # A key goes to the widget focused when the app reads it. Keys read
        # after Ctrl+S in the form would reach a field before Ctrl+S has saved
        # it, so they wait until Ctrl+S has passed through the form.
        if isinstance(event, events.Key) and not event.is_forwarded:
            if self._held_keys is not None:
                self._held_keys.append(event)
                return
            if event.key == "ctrl+s" and isinstance(self.screen, MachineForm):
                held: list[events.Key] = []
                self._held_keys = held

                def backstop() -> None:
                    # Only this hold: a later one has a list of its own.
                    if self._held_keys is held:
                        self._release_keys()

                self.set_timer(KEY_HOLD_LIMIT, backstop)
            elif self._rebuilding and len(self.screen_stack) == 1:
                # The rebuild removes the focused list before a key sent to
                # it reaches the bindings. Quitting is the one action on.
                if self._quits(event):
                    await self.run_action("quit")
                    return
        await super().on_event(event)

    def on_key(self, event: events.Key) -> None:
        # Ctrl+S has come back up from the form; its save runs next, before
        # the keys held after it.
        if event.key == "ctrl+s":
            self._release_keys()

    def _release_after_form(self, screen: object) -> None:
        # A Ctrl+S read after a key that closes the form, such as Escape, may
        # never come back up from the closed form. That Ctrl+S saved nothing,
        # so the keys after it do what they would without it: on the browser
        # a key sent with the form still open is lost, and only quitting acts.
        if not isinstance(screen, MachineForm):
            self._release_keys(quit_only=True)

    def _quits(self, key: events.Key) -> bool:
        active = self.screen.active_bindings.get(key.key)
        return active is not None and active.binding.action == "quit"

    def _release_keys(self, quit_only: bool = False) -> None:
        held, self._held_keys = self._held_keys, None
        for key in held or ():
            if not quit_only or self._quits(key):
                self.post_message(events.Key(key.key, key.character))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "toggle_key_panel":
            # Dimmed, not hidden, so the footer keeps its keys during a
            # rebuild or a connect.
            return True if self._browsing() else None
        if action == "close_key_panel":
            return self._browsing() and bool(self.query(HelpPanel))
        if action == "refresh":
            ready = (
                self.checker is not None
                and self._browsing()
                and self.machines
                and not self._resolves_running
            )
            return True if ready else None
        if action == "add":
            return True if self._browsing() and self.config_path is not None else None
        if action == "key_setup":
            index = self._selected_index()
            if index is None:
                return None
            machine = self.machines[index]
            # A missing alias can't be reached, and a new key needs a file to go in.
            if machine.alias in self._missing or (
                machine.alias is None
                and machine.key is None
                and self.config_path is None
            ):
                return None
            return True
        if action == "update_alias":
            index = self._selected_index()
            # Hidden, not dimmed: it appears only with a rename offer.
            return (
                index is not None
                and self.config_path is not None
                and self._rename_offer(self.machines[index]) is not None
            )
        if action in ("connect", "open_link", "edit", "delete"):
            index = self._selected_index()
            if index is None:
                return None
            if action == "connect" and self.machines[index].alias in self._missing:
                # Hidden until the alias is fixed; U takes its place.
                return False
            if action in ("edit", "delete") and self.config_path is None:
                return None
            if action == "open_link" and not self.machines[index].links:
                return None
        return True

    def _rewrite_warning(self) -> str | None:
        """Why a save would lose text, when the file is not in Workbench's format."""
        if self.file_text is None or self.file_text == format_machines(self.machines):
            return None
        backup = _display_text(backup_path(self.config_path).name)
        return (
            "Saving rewrites the file without its comments or formatting; "
            f"the old file is kept as {backup}."
        )

    def _form(
        self,
        machine: Machine | None,
        save: Callable[[Machine], str | None],
        ids_in_use: Callable[[], Collection[str]],
    ) -> MachineForm:
        folder = ssh_folder()

        def rewrite_warning() -> str | None:
            warning = self._rewrite_warning()
            return warning and f"{warning} Press Ctrl+S again to save."

        return MachineForm(
            machine,
            ids_in_use=ids_in_use,
            # Workbench's own exported entries are not the user's Host names.
            host_names=(
                host_names(folder, skip=folder / EXPORT_NAME)
                if folder is not None
                else ()
            ),
            save=save,
            rewrite_warning=rewrite_warning,
        )

    def action_toggle_key_panel(self) -> None:
        """Show or hide the key panel: the navigation keys and Workbench's own.
        Inside the panes, so the header and footer keep the full width."""
        if self.check_action("toggle_key_panel", ()) is not True:
            return
        if panels := self.query(HelpPanel):
            panels.remove()
        else:
            self.query_one("#panes").mount(KeyHelp())

    def action_close_key_panel(self) -> None:
        """Close the key panel, which Escape does as well as a second ?."""
        if self.check_action("close_key_panel", ()) is not True:
            return
        self.query(HelpPanel).remove()

    def action_add(self) -> None:
        if self.check_action("add", ()) is not True:
            return

        def save(machine: Machine) -> str | None:
            return self._save_one([*self.machines, machine], len(self.machines))

        self.push_screen(
            self._form(None, save, lambda: {machine.id for machine in self.machines})
        )

    def action_edit(self) -> None:
        index = self._selected_index()
        if index is None or self.check_action("edit", ()) is not True:
            return
        original = self.machines[index]

        def save(machine: Machine) -> str | None:
            machines = list(self.machines)
            ids = [item.id for item in machines]
            # After an outside change the machine may have moved or vanished.
            position = ids.index(original.id) if original.id in ids else len(machines)
            machines[position : position + 1] = [machine]
            return self._save_one(machines, position)

        self.push_screen(
            self._form(
                original,
                save,
                lambda: {m.id for m in self.machines if m.id != original.id},
            )
        )

    def action_delete(self) -> None:
        index = self._selected_index()
        if index is None or self.check_action("delete", ()) is not True:
            return
        machine = self.machines[index]

        def answered(confirmed: bool | None) -> None:
            if not confirmed:
                return
            remaining = [item for item in self.machines if item.id != machine.id]
            problem = self._save(
                remaining, min(index, len(remaining) - 1), retry="delete"
            )
            if problem:
                self._show_result(problem, Glyph.FAILURE)
            else:
                self._show_result(
                    f"Deleted machine {index + 1}: {_display_text(machine.id)}.",
                    Glyph.OTHER,
                )

        self.push_screen(ConfirmDelete(machine, self._rewrite_warning()), answered)

    def action_update_alias(self) -> None:
        index = self._selected_index()
        if index is None or self.check_action("update_alias", ()) is not True:
            return
        machine = self.machines[index]
        new = self._rename_offer(machine)
        warning = self._rewrite_warning()
        if warning is not None and self._update_armed != (machine.id, new):
            self._update_armed = (machine.id, new)
            self._show_result(f"{warning} Press U again to update.", Glyph.OTHER)
            return
        self._update_armed = None
        machines = list(self.machines)
        machines[index] = replace(machine, alias=new)
        problem = self._save(machines, index, retry="update")
        if problem:
            self._show_result(problem, Glyph.FAILURE)
        else:
            self._show_result(
                f"Updated machine {index + 1}: {_display_text(machine.id)} "
                f"now uses alias {_display_text(new)}.",
                Glyph.OTHER,
            )

    def _save_one(self, machines: list[Machine], position: int) -> str | None:
        problem = self._save(machines, position)
        if problem is None:
            # Saving from the form confirms the alias, even one no longer listed.
            if machines[position].alias in self._missing:
                self._forget_alias(machines[position].alias)
            # Offered after the rebuild, once the form has closed.
            self._include_offer = machines[position].export_alias
            saved = _display_text(machines[position].id)
            self._show_result(f"Saved machine {position + 1}: {saved}.", Glyph.OTHER)
        return problem

    def _save(
        self, machines: list[Machine], select: int, retry: str = "save"
    ) -> str | None:
        """Write the file and rebuild the panes; return a problem to show, if any."""
        stale = False

        def backup_failed() -> None:
            nonlocal stale
            stale = True

        try:
            text = save_machines(
                self.config_path, machines, self.file_text, backup_failed=backup_failed
            )
        except FileChangedError:
            return self._reload_after_outside_change(retry)
        except SaveError as error:
            return str(error)
        self.machines = tuple(machines)
        self.file_text = text
        self.config_supplied = True
        # Rewritten from the machine file on every save.
        self._export_problem = self._write_exports()
        self._backup_note = (
            f"The backup {_display_text(backup_path(self.config_path).name)} could "
            "not be replaced; it holds an older copy."
            if stale
            else None
        )
        self._rebuilding = True
        self.call_later(self._rebuild, select)
        return None

    def _reload_after_outside_change(self, retry: str) -> str:
        machines: list[Machine] = []
        text = None
        if self.config_path.exists():
            try:
                machines, text = read_machines(self.config_path)
            except ConfigError as error:
                detail = str(error).removeprefix("configuration: ")
                return (
                    "The machine file changed outside Workbench and now has an "
                    f"error: {detail}. Fix the file, then {retry} again."
                )
        # Keep the same machine selected, not the same row: a connect must not
        # go to whichever machine moved into that position.
        index = self._selected_index_any()
        selected = self.machines[index].id if index is not None else None
        ids = [machine.id for machine in machines]
        self.machines = tuple(machines)
        self.file_text = text
        self.config_supplied = text is not None
        self._rebuilding = True
        self.call_later(self._rebuild, ids.index(selected) if selected in ids else 0)
        return (
            "The machine file changed outside Workbench and was reloaded. "
            f"Check the list, then {retry} again."
        )

    def _selected_index_any(self) -> int | None:
        """The list's selection even while a form is open on top of it."""
        machine_list = self._machine_list()
        index = machine_list.index if machine_list is not None else None
        return index if index is not None and index < len(self.machines) else None

    async def _rebuild(self, select: int) -> None:
        if not self.is_running:
            return
        self._initial_index = min(max(select, 0), max(len(self.machines) - 1, 0))
        panes = self.query_one(MachinePanes)
        try:
            await panes.recompose()
        finally:
            self._rebuilding = False
        # A new list, and the panes' size did not change: no resize caps it.
        panes.cap_list()
        # The new details are composed without the class.
        self._stack_details(self.size.width)
        self._update_summary()
        machine_list = self._machine_list()
        if machine_list is not None:
            self._show_position(self._initial_index)
            self._show_details(self._initial_index)
            # The browser may sit under a form; focus returns here when it closes.
            self.screen_stack[0].set_focus(machine_list)
            # The rebuilt panes are composed without the class.
            self._mark_pane(machine_list, True)
            # The list scrolled to its new index before it had a size; scroll
            # again once the screen has laid it out.
            if machine_list.highlighted_child is not None:
                machine_list.call_after_refresh(
                    machine_list.scroll_to_widget,
                    machine_list.highlighted_child,
                    animate=False,
                )
        self.refresh_bindings()
        if self.checker is not None:
            self._start_round(resolve=False)
        if self._backup_note is not None:
            # The save's own result is shown by now; the note ends it. K's
            # result ends with the machine's ID and no full stop.
            slot = self.result.connection
            stop = "" if slot.message.endswith(".") else "."
            self._show_result(f"{slot.message}{stop} {self._backup_note}", slot.glyph)
            self._backup_note = None
        if self._export_problem is not None:
            saved = self.result.connection.message
            self._show_result(f"{saved} {self._export_problem}", Glyph.FAILURE)
            self._export_problem = None
            # The Include line would only point at a file that wasn't written,
            # and answering the question would hide this message.
            self._include_offer = False
        if self._include_offer and self._browsing():
            self._include_offer = False
            self._offer_include()

    def _write_exports(self) -> str | None:
        """Rewrite Workbench's own SSH config file; return a problem to show."""
        folder = ssh_folder()
        if folder is None:
            if any(machine.export_alias for machine in self.machines):
                return "Could not find your SSH folder for exported aliases."
            return None
        try:
            # A relative --config path would name a different file elsewhere.
            write_exports(folder, self.machines, self.config_path.absolute())
        except ExportError as error:
            return str(error)
        return None

    def _offer_include(self) -> None:
        """Ask for the Include line unless the SSH config has it or N was said."""
        folder = ssh_folder()
        if folder is None or self._include_declined:
            return
        config = folder / "config"
        try:
            exists = config.is_file()
            text = config.read_bytes().decode("utf-8", "replace") if exists else ""
        except OSError:
            return
        if include_present(text):
            return
        self.push_screen(
            ConfirmInclude(config, exists),
            lambda add: self._include_answered(config, exists, bool(add)),
        )

    def _include_answered(self, config: Path, exists: bool, add: bool) -> None:
        if not add:
            self._include_declined = True
            self._show_result(
                "Exported aliases work once your SSH config starts with: "
                f"{INCLUDE_LINE}",
                Glyph.OTHER,
            )
            return
        try:
            add_include(config)
        except ExportError as error:
            self._show_result(str(error), Glyph.FAILURE)
            return
        path = _display_text(str(config))
        self._show_result(
            f'Added "{INCLUDE_LINE}" to {path}; a copy is in {BACKUP_NAME}.'
            if exists
            else f'Created {path} with "{INCLUDE_LINE}".',
            Glyph.OTHER,
        )

    def action_open_link(self) -> None:
        if self._links_closed.is_set():
            return
        index = self._selected_index()
        if index is None:
            return
        if self._link_request is not None:
            self._show_link_result(
                self._link_request,
                "browser request still pending. Wait or Q to quit.",
                Glyph.OTHER,
            )
            return
        machine = self.machines[index]
        if not machine.links:
            return
        if len(machine.links) == 1:
            self._open_machine_link(LinkRequest(machine, machine.links[0], index + 1))
            return

        def picked(link: Link | None) -> None:
            if link is not None:
                self._open_machine_link(LinkRequest(machine, link, index + 1))

        self.push_screen(LinkPicker(machine), picked)

    def _open_machine_link(self, request: LinkRequest) -> None:
        if self._links_closed.is_set() or self._link_request is not None:
            return
        self._link_request = request
        self._show_link_result(
            request, "browser request pending. Q still quits.", Glyph.OTHER
        )
        # Textual's executor workers can delay interpreter shutdown. One daemon
        # thread lets Q finish even when the OS opener does not return.
        try:
            Thread(target=self._launch_link, args=(request,), daemon=True).start()
        except RuntimeError:
            self._link_request = None
            self._show_link_result(request, LinkResult.FAILED.value, Glyph.FAILURE)

    def _launch_link(self, request: LinkRequest) -> None:
        if self._links_closed.is_set():
            return
        try:
            result = open_link(request.link.url)
        except Exception:
            # An unexpected opener error must not print private data from a
            # background traceback into the terminal.
            result = LinkResult.FAILED
        if not self._links_closed.is_set():
            try:
                self.post_message(LinkFinished(request, result))
            except RuntimeError:
                # The event loop may close between the guard and enqueue.
                pass

    def on_link_finished(self, message: LinkFinished) -> None:
        if (
            self._links_closed.is_set()
            or not self.is_running
            or message.request is not self._link_request
        ):
            return
        self._link_request = None
        self._show_link_result(
            message.request,
            message.result.value,
            Glyph.OPENED if message.result is LinkResult.ACCEPTED else Glyph.FAILURE,
        )

    def _show_link_result(
        self, request: LinkRequest, result: str, glyph: Glyph
    ) -> None:
        line = self.result
        line.show(
            line.link,
            f"{_display_text(request.link.name)} {result} "
            f"Machine {request.position}: {_display_text(request.machine.id)}",
            glyph,
        )

    def on_unmount(self) -> None:
        self._links_closed.set()
        self._link_request = None
        self._status_closed.set()

    def action_connect(self) -> None:
        index = self._selected_index()
        if index is None or self.check_action("connect", ()) is not True:
            return
        machine = self.machines[index]

        def connect() -> tuple[str, Glyph]:
            try:
                address = self._online_address(machine)
                status = (
                    launch_ssh(machine, address)
                    if address is not None
                    else launch_ssh(machine)
                )
            except SSHLaunchError as error:
                return str(error), Glyph.FAILURE
            except KeyboardInterrupt:
                return "SSH interrupted. Press C to retry or Q to quit.", Glyph.FAILURE
            message = f"SSH exited with status {status}."
            if status == 0:
                return message, Glyph.SUCCESS
            message += (
                " Check the SSH client's message and alias; C retries."
                if machine.alias is not None
                else " Check the SSH client's message and the "
                "machine's settings; C retries."
            )
            return message, Glyph.FAILURE

        with ssh_handoff():
            message, glyph = self._hand_off(connect, (_NO_HANDOFF, Glyph.FAILURE))
            self._show_result(
                f"{message} Machine {index + 1}: {_display_text(machine.id)}", glyph
            )

    def _hand_off[T](self, steps: Callable[[], T], unsupported: T) -> T:
        """Run `steps` with the terminal handed to native tools; `unsupported`
        is the result when this terminal can't be handed off.

        Textual 8.2.8 resumes only when its suspend block exits normally, so
        `steps` handles its own expected errors: one that escapes would leave
        the terminal unrestored.
        """
        machine_list = self.query_one(ListView)
        self._connecting = True
        self.refresh_bindings()
        try:
            with self.suspend():
                return steps()
        except SuspendNotSupported:
            return unsupported
        finally:
            self._connecting = False
            machine_list.focus()
            self.refresh_bindings()

    def action_key_setup(self) -> None:
        index = self._selected_index()
        if index is None or self.check_action("key_setup", ()) is not True:
            return
        machine = self.machines[index]
        if machine.alias is None or self.checker is None:
            self._open_key_setup(machine, None)
            return
        if self._key_waiting == machine:
            self._show_key_result(
                machine,
                f"Still looking up {machine.alias} in your SSH config.",
                Glyph.OTHER,
            )
            return
        # Key setup is one of the moments ssh -G may run: it names the keys
        # the alias offers.
        self._key_waiting = machine
        self._key_lookup += 1
        arguments = (self._key_lookup, machine)
        if not self._start_thread(self._resolve_key_target, arguments):
            self._key_waiting = None
            self._open_key_setup(machine, None)

    def _resolve_key_target(self, lookup: int, machine: Machine) -> None:
        if self._status_closed.is_set():
            return
        try:
            target = self.checker.resolve_alias(machine.alias)
        except Exception:
            target = None
        if not self._status_closed.is_set():
            try:
                self.post_message(KeyTargetResolved(lookup, target))
            except RuntimeError:
                # The event loop may close between the guard and enqueue.
                pass

    def on_key_target_resolved(self, message: KeyTargetResolved) -> None:
        if self._status_closed.is_set() or not self.is_running:
            return
        waiting = self._key_waiting
        if waiting is None or message.lookup != self._key_lookup:
            # The user moved on, or this is an earlier lookup's answer.
            return
        self._key_waiting = None
        # U saves without opening a screen, so the machine may have changed,
        # and the review may have found its alias missing since K.
        index = self._selected_index()
        if (
            index is not None
            and self.machines[index] == waiting
            and self.check_action("key_setup", ()) is True
        ):
            self._open_key_setup(waiting, message.target)

    def _drop_key_wait(self, _: object = None) -> None:
        self._key_waiting = None

    def _open_key_setup(self, machine: Machine, target: AliasTarget | None) -> None:
        folder = ssh_folder()
        if folder is None:
            self._show_key_result(
                machine, "Could not find your SSH folder.", Glyph.FAILURE
            )
            return
        # Only a direct machine without a key gets a key saved into the file.
        warning = (
            self._rewrite_warning()
            if machine.alias is None and machine.key is None
            else None
        )
        try:
            choices = self._key_choices(machine, target, folder)
        except (SSHLaunchError, KeySetupError) as error:
            # A machine key under "~" needs the home folder, and a valid .pub.
            self._show_key_result(machine, str(error), Glyph.FAILURE)
            return
        unlisted = _unlisted_text(_unlisted_keys(target, folder))
        if not choices:
            # Without a choice, Create would be offered unless its name is taken.
            message = (
                "No key to offer: your SSH folder has no valid .pub file, and a "
                f"key named {new_key_path(folder, machine.id).name} already "
                "exists; nothing was installed."
            )
            if unlisted:
                message += f" {unlisted}"
            self._show_key_result(machine, message, Glyph.FAILURE)
            return
        self.push_screen(
            KeySetup(machine, choices, warning, unlisted),
            lambda plan: self._key_plan_chosen(machine.id, plan),
        )

    def _key_choices(
        self, machine: Machine, target: AliasTarget | None, folder: Path
    ) -> list[KeyChoice]:
        """The machine's own key; else the alias's keys, the folder's and a new one."""
        if machine.alias is None and machine.key is not None:
            if (
                not machine.key.startswith(("~/", "~\\"))
                and not Path(machine.key).is_absolute()
            ):
                # A shared machine file may hold the other system's absolute
                # form, which this one resolves against the working folder or
                # its drive.
                raise KeySetupError(
                    "This machine's key is a path for another system; "
                    "nothing was installed."
                )
            private = Path(key_argument(machine.key))
            # Raises KeySetupError when its .pub is missing or not valid.
            read_public_key(private.with_name(f"{private.name}.pub"))
            label = f"{machine.key} (this machine's key)"
            return [KeyChoice(private, label)]
        home = _home() if ssh_folder_override() is None else None
        choices: list[KeyChoice] = []
        named: list[Path] = []
        by_key: list[Path] = []
        if target is not None:
            named = identity_paths(target.identity_files, folder)
            # SSH reads a key named only by its .pub through an agent alone.
            by_key = identity_paths(
                [
                    value
                    for value in target.identity_files
                    if not value.endswith(".pub")
                ],
                folder,
            )
            for private in named:
                if _has_public_key(private):
                    label = f"{private.name}.pub (your SSH config offers this)"
                    failed_hint = (
                        None
                        if private in by_key
                        else _agent_hint(machine.alias, private, home)
                    )
                    choices.append(KeyChoice(private, label, failed_hint=failed_hint))
        offered = {choice.private for choice in choices}
        for public in public_key_files(folder):
            private = public.with_name(public.name.removesuffix(".pub"))
            if private not in offered:
                choices.append(_key_choice(machine, target, private, public.name, home))
        new = new_key_path(folder, machine.id)
        # A dangling link counts: ssh-keygen -f would write where it points.
        taken = (new, Path(f"{new}.pub"))
        if not any(path.exists(follow_symlinks=False) for path in taken):
            label = f"Create a new key: {new.name}"
            if new in named:
                # The config already names the key Create would make.
                failed_hint = (
                    None if new in by_key else _agent_hint(machine.alias, new, home)
                )
                choices.append(KeyChoice(new, label, True, failed_hint=failed_hint))
            else:
                choices.append(_key_choice(machine, target, new, label, home, True))
        return choices

    def _key_plan_chosen(self, machine_id: str, plan: KeyPlan | None) -> None:
        ids = [machine.id for machine in self.machines]
        if plan is not None and machine_id in ids:
            index = ids.index(machine_id)
            self._run_key_setup(index, self.machines[index], plan)

    def _run_key_setup(self, index: int, machine: Machine, plan: KeyPlan) -> None:
        """Create, install and test the key in one terminal handoff."""
        setting = machine.key
        if machine.alias is None and setting is None:
            home = _home() if ssh_folder_override() is None else None
            try:
                setting = key_setting(plan.choice.private, home)
            except KeySetupError as error:
                self._show_key_result(machine, str(error), Glyph.FAILURE)
                return
        if plan.windows and not plan.choice.create:
            # cmd.exe limits the command's length, so a large RSA key is refused
            # before the handoff; a new Ed25519 key always fits.
            private = plan.choice.private
            try:
                windows_install_command(
                    read_public_key(private.with_name(f"{private.name}.pub"))
                )
            except KeySetupError as error:
                self._show_key_result(machine, str(error), Glyph.FAILURE)
                return
        # Counted from here, so a Ctrl+C while the terminal is handed over
        # stops the first step too.
        pressed = ctrl_c_count()

        def steps() -> tuple[str, bool]:
            try:
                return self._key_steps(machine, plan, setting, pressed)
            except (SSHLaunchError, KeySetupError) as error:
                return str(error), False
            except KeyboardInterrupt:
                # A safety net: the shield turns Ctrl+C into a count, and a
                # step's own KeyboardInterrupt names that step.
                return "Key setup interrupted.", False

        with ssh_handoff():
            message, works = self._hand_off(steps, (_NO_HANDOFF, False))
            # Windows runs Workbench's Ctrl+C handler on a thread of its own,
            # which can lose the race with a test that exits 0; handing the
            # terminal back gives it time to arrive.
            if works and ctrl_c_count() != pressed:
                works = False
                message = _test_failed(machine, setting, None, None)
        glyph = Glyph.SUCCESS if works else Glyph.FAILURE
        if works and setting != machine.key:
            machines = list(self.machines)
            machines[index] = replace(machine, key=setting)
            problem = self._save(machines, index, retry="set up the key")
            message += (
                f" {problem}"
                if problem
                else (" The key is saved as this machine's key.")
            )
            if problem:
                # Login works, but the key was not saved as the machine's.
                glyph = Glyph.FAILURE
        self._show_key_result(machine, message, glyph)

    def _key_steps(
        self, machine: Machine, plan: KeyPlan, setting: str | None, pressed: int
    ) -> tuple[str, bool]:
        """Runs while the terminal is handed over; returns the result and
        whether key-only login works, which a new machine key needs before
        it is saved. `pressed` is the Ctrl+C count when the handoff began."""
        choice = plan.choice

        def run(arguments: list[str], name: str = "SSH") -> int | None:
            # A step's status, or None once Ctrl+C has reached Workbench: Windows
            # ssh can exit 0 after it, and no later step may start.
            if ctrl_c_count() != pressed:
                return None
            try:
                status = run_native(arguments, name)
            except KeyboardInterrupt:
                return None
            if interrupted(status) or ctrl_c_count() != pressed:
                return None
            return status

        if choice.create:
            _note("SSH Workbench: creating the key; ssh-keygen asks for a passphrase.")
            status = run(keygen_arguments(choice.private, machine.id), "ssh-keygen")
            if status is None:
                return (
                    "Key setup interrupted while creating the key; "
                    "nothing was installed."
                ), False
            if status != 0:
                return (
                    f"ssh-keygen exited with status {status}; nothing was installed.",
                    False,
                )
        key = read_public_key(choice.private.with_name(f"{choice.private.name}.pub"))
        address = self._online_address(machine)
        command = (
            windows_install_command(key) if plan.windows else posix_install_command(key)
        )
        ssh = find_ssh()
        if ctrl_c_count() != pressed:
            return (
                "Key setup interrupted before the install; nothing was installed.",
                False,
            )
        _note("SSH Workbench: installing the key; SSH may ask for the password.")
        status = run([ssh, *install_arguments(machine, address, command)])
        if status is None:
            return (
                "Key setup interrupted during the install; login was not tested.",
                False,
            )
        if status != 0:
            return (
                f"Installing the key failed (SSH exited with status {status}); "
                "login was not tested."
            ), False
        tested = machine if setting is None else replace(machine, key=setting)
        _note("SSH Workbench: testing key-only login.")
        status = run([ssh, *login_test_arguments(tested, address)])
        if status == 0:
            # A hint means the alias's config doesn't name this key, or couldn't
            # be read, so SSH may have offered other keys and the test cannot
            # show which one worked.
            if choice.hint:
                return (
                    "Key-only login works, but SSH may have used another key. "
                    f"{choice.hint}"
                ), True
            return "Key login works.", True
        return _test_failed(
            machine, setting, status, choice.hint or choice.failed_hint
        ), False

    def _show_key_result(self, machine: Machine, message: str, glyph: Glyph) -> None:
        ids = [item.id for item in self.machines]
        position = ids.index(machine.id) + 1 if machine.id in ids else "?"
        self._show_result(
            f"{_display_text(message)} Machine {position}: {_display_text(machine.id)}",
            glyph,
        )


def _home() -> Path | None:
    try:
        return Path.home()
    except RuntimeError:
        return None


def _note(line: str) -> None:
    """Print an informational line while the terminal is handed over. A stdout
    that fails loses the line, never the handoff: Textual 8.2.8 resumes only
    when its suspend block exits normally."""
    try:
        print(line, flush=True)
    except OSError, ValueError:
        pass


def _test_failed(
    machine: Machine, setting: str | None, status: int | None, hint: str | None
) -> str:
    """Why the login test did not show key login works; `status` is None when
    Ctrl+C interrupted it, and an interrupted test says nothing about keys."""
    if status is None:
        message = "The key was installed, but the login test was interrupted."
    else:
        message = (
            "The key was installed, but key-only login failed "
            f"(SSH exited with status {status})."
        )
        if hint:
            message += f" {hint}"
    if setting != machine.key:
        message += " The key was not saved as this machine's key."
    return message


def _has_public_key(private: Path) -> bool:
    try:
        read_public_key(private.with_name(f"{private.name}.pub"))
    except KeySetupError:
        return False
    return True


def _unlisted_keys(target: AliasTarget | None, folder: Path) -> list[str]:
    """Keys an alias's config offers that exist but have no valid `.pub`; the
    private file is only checked to exist, never opened."""
    if target is None:
        return []
    return [
        private.name
        for private in identity_paths(target.identity_files, folder)
        if private.is_file() and not _has_public_key(private)
    ]


def _unlisted_text(names: Sequence[str]) -> str | None:
    if not names:
        return None
    if len(names) == 1:
        return (
            f"Not listed: {names[0]}, which your SSH config offers, has no valid "
            ".pub file."
        )
    listed = f"{', '.join(names[:-1])} and {names[-1]}"
    return (
        f"Not listed: {listed}, which your SSH config offers, have no valid .pub file."
    )


def _identity_value(private: Path, home: Path | None) -> str:
    if home is not None and private.parent == home / ".ssh":
        return f"~/.ssh/{private.name}"
    value = str(private)
    return f'"{value}"' if " " in value else value


def _agent_hint(alias: str, private: Path, home: Path | None) -> str:
    return (
        f"Your SSH config names {private.name}.pub for {alias}, which SSH uses "
        "only through an agent that holds the key; without one, add this line "
        f"under Host {alias}: IdentityFile {_identity_value(private, home)}"
    )


def _key_choice(
    machine: Machine,
    target: AliasTarget | None,
    private: Path,
    label: str,
    home: Path | None,
    create: bool = False,
) -> KeyChoice:
    """A choice that an alias's own SSH config does not name explains the line
    it would need; Workbench never edits that config."""
    alias = machine.alias
    if alias is None:
        return KeyChoice(private, label, create)
    if target is None:
        # Without an answer from ssh -G, which keys the config names is unknown.
        note = (
            f"Your SSH config couldn't be read for {alias}, so Workbench can't "
            "tell whether it names this key."
        )
        return KeyChoice(private, label, create, note, note)
    line = f"IdentityFile {_identity_value(private, home)}"
    note = (
        f"Your SSH config doesn't name this key for {alias}. Add this line under "
        f"Host {alias}; Workbench never edits the config: {line}"
    )
    if target is not None and target.identities_only:
        hint = (
            f"Your SSH config offers only its own keys for {alias} (IdentitiesOnly); "
            f"add this line under Host {alias}: {line}"
        )
    else:
        hint = (
            f"Your SSH config doesn't name this key for {alias}; add this line "
            f"under Host {alias}: {line}"
        )
    return KeyChoice(private, label, create, note, hint)
