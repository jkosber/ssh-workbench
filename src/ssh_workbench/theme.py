"""Workbench's look: its Textual theme, each status state's colors and the
app's stylesheet, built from those colors.
"""

from textual.theme import Theme

from ssh_workbench.status import State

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


APP_CSS = (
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
