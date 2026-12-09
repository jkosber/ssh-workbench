"""The details pane's text: URL and direct-target wrapping, the link lines and
details width they are drawn in, and the widgets that show a machine's
links and its connect value.
"""

from collections.abc import Callable, Sequence

from textual.content import Content
from textual.geometry import Size
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Static

from ssh_workbench.config import Link
from ssh_workbench.display import display_text as _display_text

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
