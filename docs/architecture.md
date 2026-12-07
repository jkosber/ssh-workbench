# Architecture

How SSH Workbench is built and why. What users see is in
[the user guide](guide.md); this document covers modules, boundaries and the
decisions behind them.

| Section | Covers |
| --- | --- |
| [Overview](#overview) | The modules and every outside effect |
| [Decisions](#decisions) | Toolchain choices |
| [CLI and startup](#cli-and-startup) | Arguments, the default file, errors before the screen |
| [Machine browser](#machine-browser) | The list, details, footer and rebuilds |
| [Machine file](#machine-file) | Loading, validation rules and the [Python API](#python-api) |
| [Editing and saving](#editing-and-saving) | Forms and the only file writes |
| [Live status](#live-status) | Port checks, `ssh -G` and rounds |
| [Rename detection](#rename-detection) | The state file and rename offers |
| [Exported aliases](#exported-aliases) | The generated SSH config and the `Include` line |
| [Key setup](#key-setup) | Key choice, the two remote commands and interruption |
| [Native SSH boundary](#native-ssh-boundary) | Arguments, executable lookup, terminal handoff |
| [Browser boundary](#browser-boundary) | URL dispatch and the link worker |
| [Packaging](#packaging) | The build and the installed-wheel check |
| [Security and privacy](#security-and-privacy) | The rules every change keeps |
| [Sources](#sources) | Documentation and source code checked |

## Overview

Workbench is one Textual application. Every action with an effect outside the
process (starting a process, opening a connection, opening the browser,
writing a file) goes through a small boundary module, so tests can substitute
each one. Reading the SSH folder is limited to `sshconfig`, `keys` and
`aliases`.

```mermaid
flowchart LR
    cli[cli.py] --> config[config.py]
    cli --> app[app.py]
    app --> forms[forms.py]
    app --> status[status.py]
    app --> aliases[aliases.py]
    app --> sshconfig[sshconfig.py]
    app --> keys[keys.py]
    app --> exports[exports.py]
    app --> ssh[ssh.py]
    app --> links[links.py]
    app --> store[store.py]
    aliases --> store
    status -- "TCP port checks" --> net((Network))
    status -- "ssh -G" --> proc((Native client))
    ssh -- "ssh, ssh-keygen" --> proc
    links -- "startfile, gio open" --> browser((Browser))
    store -- "machine file, .bak, state" --> files((Files))
    exports -- "ssh-workbench.config, Include" --> files
```

### Module map

| Path | Responsibility |
| --- | --- |
| `src/ssh_workbench/cli.py` | Entry point: help and version, default-file location, loading, starting the app |
| `src/ssh_workbench/config.py` | TOML loading and formatting, schema 1 and 2 validation, `Machine` and `Link` records and the shared field rules. No Textual, subprocesses or filesystem search |
| `src/ssh_workbench/store.py` | The only file writing: outside-change check, `.bak` copy and atomic replace of the machine file; `replace_atomically` also writes the alias state file |
| `src/ssh_workbench/aliases.py` | The alias state file and the rename review: which aliases vanished and the one new name each probably became |
| `src/ssh_workbench/sshconfig.py` | The SSH folder and the literal `Host` names from its `config` and `Include` files; nothing else is interpreted |
| `src/ssh_workbench/app.py` | Textual app: machine list, details, label rows, the result line, the key panel, the link picker (`LinkPicker`, `LinkOptions`, `link_prompt`) and the C/U/O/A/E/X/K/R/?/Q actions |
| `src/ssh_workbench/forms.py` | The modal base `WorkbenchModal`, `hint_row`, the `Ring` and `Box` marks and `marked`; the machine form, the delete and Include questions and the key-setup picker |
| `src/ssh_workbench/display.py` | Literal display of configuration text, with nonprinting characters escaped |
| `src/ssh_workbench/status.py` | The only network code: TCP port checks, the `ssh -G` alias resolver and the per-machine status rules |
| `src/ssh_workbench/ssh.py` | Native SSH boundary: machine recheck, argument list, executable lookup, child process and SIGINT guard |
| `src/ssh_workbench/exports.py` | Exported aliases: the generated `ssh-workbench.config`, the `Include` check and its one-line insert with a backup |
| `src/ssh_workbench/keys.py` | Key setup: public-key validation, the `.pub` listing, new key names, `ssh-keygen` arguments and the two fixed install commands |
| `src/ssh_workbench/links.py` | Browser boundary: URL recheck and operating-system dispatch |
| `src/ssh_workbench/__main__.py` | `python -m ssh_workbench` |
| `tests/` | Loader, CLI, boundary and headless UI tests with fictional data |
| `scripts/check_package.py` | Installs the wheel from `uv build` in a temporary environment and checks it |
| `scripts/package_smoke.py` | The installed-wheel loader, headless app, blocked-opener quit and first-save checks, run by `check_package.py` with `python -I` |
| `scripts/external_boundaries.py` | The shared list of process, network and browser entry points that tests, fixtures and the package check reject |
| `scripts/check_terminal.py` | Interactive terminal handoff check with harmless local children instead of SSH |
| `scripts/check_links.py` | Interactive link check with substituted openers; never opens a real browser |
| `scripts/check_keys.py` | Interactive key-setup check with local children and fictional keys |
| `scripts/check_shells.py` | Prints a POSIX sh script that runs the key install command from each login shell, with a temporary HOME and a fictional key; it runs nothing itself |
| `examples/` | Fictional configuration |
| `.github/` | CI and the pull-request template |

`cli` imports `config` and, after argument parsing, `app`. `app` uses `forms`,
`store`, `sshconfig`, `status`, `aliases`, `keys`, `exports`, `display`, `ssh`
and `links`, which reuse validation from `config`; `links` also uses `ssh` for
its absolute-`PATH` executable lookup, and `aliases` writes through `store`.
Only `__main__` imports `cli`.

## Decisions

| Decision | Reason |
| --- | --- |
| Python 3.14.10 for development, minimum >=3.14 | A supported stable interpreter: 3.14.7 at bootstrap, 3.14.8 since Task 17 and 3.14.10 since the dependency update of 2026-11-22, each for its security fixes; one version keeps the CI matrix small |
| Textual as the only direct runtime dependency, below 9 | Terminal layout, keyboard handling and headless tests without a web backend; the terminal handoff was verified only on 8.2.8 |
| The look from Textual's own theme, CSS and breakpoints | No second UI library. pixel (pixelgui.com), considered in Task 20, is a TypeScript toolkit that runs on Windows only through WSL |
| Standard-library argparse and metadata | Help and version need no extra CLI framework or duplicated version constant |
| uv with its build backend and a `src/` layout | One tool for environments, a committed lockfile and installable artifacts; tests exercise an installed package |
| pytest plus pytest-asyncio; Ruff | Small test and quality toolset with the same commands locally and in CI |
| No database, telemetry, service account, cloud service or AI API | Nothing to run or trust besides the user's own SSH |

## CLI and startup

The installed `ssh-workbench` entry point calls `ssh_workbench.cli.main`.
Standard-library `argparse` handles help, version and invalid options before
reading configuration or loading the TUI. Version output uses
`importlib.metadata.version`; the source of that metadata is `pyproject.toml`.

An explicit `--config PATH` calls `load_machines(Path)` once and skips the
default file entirely. Without it, `default_config_path()` names the per-user
file:

| Platform | Default file |
| --- | --- |
| Windows | `%APPDATA%\ssh-workbench\machines.toml` |
| Others | `$XDG_CONFIG_HOME/ssh-workbench/machines.toml` when that variable is absolute, else `~/.config/ssh-workbench/machines.toml` |

The XDG specification says to ignore relative values; an unset or relative
`APPDATA`, or an unresolvable home folder, means no default location.
Resolution reads only environment variables and the home folder. The default
file is loaded when `Path.exists()` is true, so a folder at that path is
reported instead of hidden; a missing file leaves the app in its
no-configuration state, which shows the path. The 0.1.0 name `projects.toml`
is not checked. Nothing searches other folders, and loading never creates or
writes anything; only a save does.

A `ConfigError` becomes an argparse error on stderr with exit status 2, before
terminal startup. Default-file errors read `default configuration file:`
followed by the loader's message without its own `configuration:` prefix, so a
user can tell which file failed without the path being printed. `--help`
prints the resolved path on its own line in an epilog that
`RawDescriptionHelpFormatter` does not rewrap, escaped for display and for the
output encoding. argparse %-formats an epilog only when it contains
`%(prog)`, so `%` is doubled only then.

## Machine browser

`SSHWorkbenchApp(machines, config_path, file_text, checker)` receives
validated records in file order and the text they were read from. It retains
them in a tuple; `None` means no file was loaded and an empty sequence means a
loaded file contains no machines. Those states have different informative
screens, both naming `config_path`, escaped for display, when one exists: the
loaded file, or the default location, where the first save creates the file.
Only the no-file screen mentions `--config`. The app's only network calls are
the status checks in `status`; Connect delegates process I/O to the native SSH
boundary, O delegates URL dispatch to the browser boundary, and saves go
through `store`.

| Part | Rule |
| --- | --- |
| Theme | `WORKBENCH_THEME`, registered and selected in the app's constructor. Its design variables color the pane divider and the rules under the label rows (`divider`, `#5A6B85`), the focused pane's rule (`divider-focus`, the primary cyan), the list highlight and the footer keys and labels, and pin `text-muted` to a solid color so every text pair can be measured; a test holds the foreground, `text-muted` and every state color at 4.5:1 or better against the background, surface and panel, and `divider` at 3:1 or better against the background and surface. The list's selection bands are `block-cursor-background` (`#1D3A50`, focused) and `block-cursor-blurred-background` (`#1F2A38`); a second test holds both bands' foregrounds, `text-muted` and every state symbol color at 4.5:1 or better on each band, the marker's `$primary` at 3:1 or better on the surface and both bands, and the bands apart: the focused one brighter than the blurred one, which is brighter than the surface. `error` is `#F18087` (Textual resolves it as `#F08087`), light enough for a missing alias's symbol on the focused band. Status colors come from one table, `STATE_COLORS`, which gives each state a symbol color and a word color; `state_css()` turns it into the `StatusSymbol.state-*` and `#machine-status.state-*` rules that open the app's CSS. Symbols use the base colors and the details word the `$text-*` variants: online `$success`, checking `$secondary`, can't check `$warning`, alias not found `$error`. Offline and not checked both use `$text-muted`; their symbols tell them apart. Color always sits on top of a distinct symbol |
| Header | One row: the title and `#app-summary`, which shows the machine count, then each state present in `SUMMARY_ORDER` (alias not found, can't check, offline, checking, online; not checked left out) as one entry: its symbol, count and word, separated by spaces, such as `◇ 1 can't check`. A spaced middle dot (` · `) sits between the count and each entry. Only the first entry's word takes its state color; later words are muted, and every symbol keeps its color. When every machine is online or every one is not checked, one muted phrase replaces the entries: `all online` or `not checked`. Entries drop from the end until the line fits beside the title; when the count and the first entry still do not fit, the summary takes the symbol form, such as `4 · ◇1 ○1 ●2`. A phrase that does not fit falls back to `N machines`, then `N`. `_update_summary` runs after every status change, rebuild and resize. Only app-generated counts carry styles; no machine data reaches it |
| List | A Textual `ListView` starts focused on the first machine. Each row is a `ListItem` around one `Horizontal`: `RowMarker`, `StatusSymbol`, the name's `Static` (cut with an ellipsis), `RowTarget` and `RowUser`; the three row widgets are small widgets rather than `Static`s, so the name stays the row's only one. The row has no left padding, so `RowMarker` (`▌` in `$primary`) sits in column 0, visible only on `ListItem.-highlight`, focused or not. The selection band is Textual's highlight: `block-cursor-background` and `-foreground` while the list has the focus, the blurred pair otherwise. The focused cursor style (bold) reaches every child, so `#machine-list:focus > ListItem.-highlight` sets `text-style: none` and its `Static` sets bold again: only the name is bold. `_row_target` gives `RowTarget` the alias, else the address the last check found online, else the first address, through `_display_text`; its `target` is `reactive(layout=True)`, so its auto width (at most half the row) follows each status change (`_show_row_targets`). From `-xwide`, `#list-columns` (`name`, `target`, `user`, muted) sits between the label row and the list, outside its scroll; `RowTarget` takes 35% and `RowUser` 15% of the row, the name the rest. `RowUser` holds a direct machine's user, blank for an alias. The header lines up because its lead is a fixed 3-column child matching the marker and symbol, and its `padding-right: 2` matches the row's right padding plus the list's `scrollbar-gutter: stable` at `-xwide` |
| Details | The list's `Highlighted` event updates a `VerticalScroll` of `.field-row` rows, each a lowercase muted label 11 columns wide and a literal value: `status`, `connect`, `key` and `addresses` (one per line). A row with no value is hidden: `key` without a key, `addresses` for an alias machine. `_status_text` gives the symbol and word in the state's color, then ` · ` and any detail in `$text-muted` (the online address, `via alias`, a can't-check reason); a missing alias's sentence follows `. ` in `$foreground`. `_connect_text` gives `direct · user@address:port`, with the user and port only when set, the address the last check found online else the first, an IPv6 address in brackets before a port and ` · exported as ssh <id>` when exported, or `alias · <alias>`, with ` (not in your SSH config)` in `$text-error` after a review; what `ssh -G` resolves is never shown. `ConnectValue` (`#machine-connect`) keeps that text on one line and, like `LinkBlock`, draws it from its own width: `wrap_target` breaks a direct target too wide for the row before the port's colon, else after the `@`, else at the last place in the address that fits (before a `.` or `-`, or after a `:` that no `:` follows), else at the row's edge. So the port stays whole on any row that can hold it, and on a row of 7 cells or more no row of an IPv6 address starts with a colon. Each status change refreshes the selected machine's status and connect rows. The `links` row, one blank line down, holds a muted `none` or nothing; `LinkBlock` (`#machine-links`) follows it and draws every link from `link_lines`. Side by side, each name sits in a column as wide as the widest name, at most 20 cells and cut with an ellipsis, and the URL wraps inside the column after it; stacked, the name has its own line and the URL follows, indented two. `wrap_url` breaks a URL too wide for its column before the last `/`, `?`, `&` or `#` that fits, else before the last `.` or `-` that fits, else at the column edge, and never inside a leading `scheme://`; widths are cells (`Content.cell_length`). `LinkBlock` renders from its own width and overrides `get_content_height` with the same function, so its height is right on the first frame after a selection change or a resize. `_stack_details` sets `-stacked` on `#machine-details` and `LinkBlock.stacked` when `details_width`, the details pane's width computed from the screen's like the list pane's CSS, is under 48: screens under 48 columns and from 60 to 78. Under `-stacked`, each `.field-row` turns vertical and its label takes the full width. It runs on mount, from `SSHWorkbenchApp.on_resize`, because `MachinePanes.on_resize` can still see the previous layout's widths, and in `_rebuild` after `cap_list()`, because the rebuilt details lack the class. The same handler resets the pane to the top with `scroll_home(immediate=True)`, so a new selection's first frame shows its top. `#machine-status` carries a `state-<name>` class for its color |
| Layout | `HORIZONTAL_BREAKPOINTS` give the screen `-narrow` (under 60 columns), `-normal` (60 to 99), `-wide` (100 to 129) or `-xwide` (130 and up); `VERTICAL_BREAKPOINTS` give `-short` (under 24 rows) or `-tall`. CSS on those classes stacks the panes when narrow, shows `RowTarget`s from `-wide`, shows the column header and `RowUser`s and raises the list's width cap at `-xwide`, and caps the result line at two rows when short. The footer's rows follow the width in `KeyFooter`, not a class, and the details' `-stacked` class follows the details pane's width (see Details) |
| Panes | No borders. `#list-pane` and `#details-pane` each start with a `.pane-label` row: `height: 2`, its text and a bottom border. The list's shows `machines` and `#list-position` (`n/N`, set on each highlight and rebuild); the details' shows `#details-name` (bold, cut with an ellipsis) and `#details-id` (muted, at the right, at most half the row and cut with an ellipsis). The pane holding the focus has the `-focused` class: its label border is heavy `$divider-focus` and the list title `$primary`; the other's is solid `$divider`. The class is set on the list pane when it mounts and after a rebuild, then follows `DescendantFocus` and `DescendantBlur`. `#details-pane`'s left border is the divider. The list pane is `width: 40%` with `min-width: 24` and `max-width: 56` (80 at `-xwide`), and the details take the rest. Scrollbars are one column, `$divider` on `$surface`; the details keep a stable gutter. Under 60 columns `#browser` turns vertical, the list pane takes `height: auto` and the details' label row is the line between the panes. `MachinePanes.cap_list` caps the list at 40% of the screen height less its label row, in Python, because a `ListView` of `auto` height never scrolls |
| Keys | Tab and Shift+Tab switch panes; details use Textual's standard scrolling keys |
| Footer | `KeyFooter`, Textual's compact footer as a grid: `grid-columns: auto` sizes each column to its widest key, `grid-gutter: 0 2` puts two spaces between pairs, and the compact `FooterKey`'s right margin is dropped. It shows c connect, o link, a add, e edit, x delete, k key, r check, ? keys and q quit, with u update in C's place when a rename is offered and Ctrl+Q as an extra exit key; keys in `$primary`, labels in `footer-description-foreground` (`text-muted`). `columns_for` gives every key one row from 80 columns, five columns (two rows) from 45 and three columns (three rows) below; `compose` sets the count after `super().compose()`, which resets it on every recompose, and `on_resize` sets it again. It ends before the last column, because Textual leaves the bottom-right cell empty on Windows |
| Result line | `ResultLine` (`#result-line`) replaces the help, connection and link lines with two `ResultSlot`s that keep the old ids: `#connection-status` (connections, key setup, saves, deletes, U and Include answers) and `#link-status`. A slot is hidden until `show` sets it; `show` marks it `-newest` and moves it to the top. It renders a glyph, a space and the literal message: `●` success in `$success`, `×` failure in `$error`, `›` an accepted browser request in `$success`, `·` anything else in `$text-muted`; only the glyph carries a style. Alone, the newest slot may take 3 rows (2 at `-short`); with both set, the newest takes one row less and the older 1. The slot wraps the message to its width and cuts its last allowed row with `Content.truncate(..., ellipsis=True)`, because `max-height` clips without an ellipsis. The line is 1 row idle and at most 3 (2 at `-short`); `MachinePanes.on_resize` refreshes both slots, since a height-only resize changes their rows without resizing them |
| Key panel | `?` (`question_mark`, action `toggle_key_panel`) mounts `KeyHelp` in `#panes` on its `help` layer, docked right, 30 columns wide and as tall as the panes, and the next `?` removes it. So does Escape (action `close_key_panel`, `show=False`, so neither the footer nor `KeyTable` lists it); `check_action` allows it only while the panel is open and the browser is the only screen, with no connection or rebuild running, and otherwise Escape does nothing. A modal's own Escape is a priority binding and runs first: Escape in a form, question or picker closes that screen and leaves the panel for the next Escape. On the screen, Textual's `HelpPanel` split shrank the footer or, overlaid, covered its right end; inside `#panes` the header and footer keep their width. `KeyTable` lists ↑ ↓ tab pgup pgdn with Textual's descriptions in lowercase, then the app's own bindings as the footer shows them: shown and non-system, in `BINDINGS` order, the first key of each action (`c connect`, Ctrl+Q left out), as plain `Content`. Its keys are `$primary`, as in the footer, over the stock `KeyPanel`'s `$text-accent`. Textual's other stock entries are left out, so the five navigation keys fit the panel at 40x16. `check_action` dims `?` unless the browser is the only screen and no connection or rebuild runs; in a modal, Textual's binding chain stops at the modal screen, so the app's `?` never runs there |
| Empty states | No machines, no file at the default location, or no file selected: `#empty-state`, a `VerticalScroll` so a long path can scroll, holds muted lowercase lines from `_empty_lines`. Only the `a` in `· a to add` is styled, as a footer key (`$primary` bold); the path is literal `Content` on its own line. Its scrollbar track is `$background`, the screen's color |
| Modals | The form, both questions and both pickers subclass `forms.WorkbenchModal`, a `ModalScreen` whose `DEFAULT_CSS` draws the backdrop as `$background 88%` (Textual's 60% left base-screen text at up to 3.11:1; at 88% every fragment measured 1.13:1 to 1.32:1) and sizes a bordered `.frame`: `width: auto`, at most 90% of the screen each way (the key picker may take the full height) and, from 80 columns, 72 cells wide. Its own `HORIZONTAL_BREAKPOINTS` give it `-narrow` (under 60), `-normal` (60 to 79) or `-large` (80 and up), and it keeps the app's `-short`/`-tall`. The two questions and the link picker hug their content; the key picker's lists are `width: 1fr`, so its frame always sits at the cap; the form keeps `width: 90%; max-width: 100` because its fields fill the row. Each modal names its keys on its last row, a `Static.hint` built by `hint_row` from (key, label) pairs in the footer's two styles (`$footer-key-foreground bold`, `$footer-description-foreground`): `" y delete  n keep "`, `" y add  n not now "`, `" enter open  esc cancel "` and `" ↑↓ key  tab system  enter start  esc cancel "`; the form's button row, `^s save` and `esc cancel`, takes that place. Each hint row is docked at the bottom of its frame, so text that scrolls stays above it. Marks differ by shape, not color alone: `Ring` draws `●` selected and `○` not, `Box` `X` and `·`, the selected one in `$foreground` and the other in `$text-muted` (green stays Online's color); `marked` puts a `$primary` `▌` in the first cell of the highlighted picker option, as the machine list does |
| Dimmed actions | `check_action` dims every action except quitting while connecting, while a modal screen is open and while the panes rebuild after a save; it also dims C, O, E and X without a selection, O for a machine without links, and A, E and X without a file location |
| Results | Link actions do not change pane focus or selection. Connect results end with `Machine N: <id>` so they name the machine |

The label rows, list and details live in `MachinePanes`, a container whose
`compose` asks the app for its children. A save rebuilds that container with
`Widget.recompose`: `App.recompose` would rebuild whichever screen is active,
which can be an open form. Between a save and the rebuild the old list is
still mounted while the app already holds the new machines, so a `_rebuilding`
flag keeps actions and stale highlights off until the rebuild ends; the
rebuild then shows the saved machine's details and focuses the list on the
browser screen.

`_display_text` escapes nonprinting characters using Python-style
representations, including C0/C1 controls, formatting controls and
nonprinting separators. It is applied only when rendering; frozen `Machine`
and `Link` values remain untouched. Every configuration-derived `Static` uses
`markup=False`, and picker options are `Content` assembled from literal
text, whose only styles are the app's own (the `▌` marker and the muted URL
lines), with no link widgets or Rich/Textual markup interpretation.
Terminal-provided URL detection is outside the application's control.

## Machine file

`ssh_workbench.config.load_machines(path: Path) -> list[Machine]` reads only
the explicit UTF-8 file and drops a leading byte-order mark, which Windows
PowerShell 5.1 and some editors write. A folder is reported as `expected a
file, got a directory` before reading, because Windows would otherwise say
"permission denied". `parse_machines(text)` uses standard-library `tomllib`,
checks `schema_version` first and then validates that version's schema. The
frozen `Machine` dataclass holds `id`, `name`, `alias`, `user`, `addresses`,
`port`, `key`, `links` and `export_alias`; `Link` holds `name` and `url`;
tuples keep them immutable and the list preserves file order. Neither loading
nor validation depends on Textual, subprocesses or network I/O. The loader has
no default path or discovery of its own; the CLI chooses which file to pass.

Schema 1 files load as alias machines: `ssh_alias` becomes `alias`, and
`repository` and `documentation` become links named "Repository" and
"Documentation" in that order. Their errors keep `projects[N]` locations, so a
0.1.0 file reports its field errors at the same locations as before. The
version message reads `expected integer 1 or 2`.

The [user guide's schema](guide.md#schema) and the
[fictional example](../examples/machines.example.toml) describe the supported
format. Policy choices:

| Decision | Reason |
| --- | --- |
| Reject unknown fields at every level; accept an explicit empty array | Catch spelling mistakes while allowing a valid file with no machines |
| Preserve strings; reject whitespace-only strings | Avoid changing display names or reference values silently |
| Require exact integer version 1 or 2 and unique, case-sensitive IDs | Python booleans are integers too; explicit checks preserve the TOML contract |
| Either `alias` or `addresses`; `user`, `port` and `key` only with `addresses` | An alias's SSH config already decides those values; mixing them would hide which one SSH uses |
| `user` and addresses never start with `-` and contain no whitespace, controls or `@`; addresses are hostnames, IPv4 or IPv6 without a `%` zone; digits-and-dots values must be valid IPv4 | Each value stays one SSH argument and cannot become an option or a second destination |
| Accept either platform's absolute key path, or `~/` and `~\` | A machine file in a synced folder can serve Windows and Linux. A key without `~` is the running system's absolute path: on the other system K refuses it ("This machine's key is a path for another system; nothing was installed.") while C still passes it to SSH as given, so a machine file used from both systems should name its keys with `~/` |
| Reject `"`, `%`, `${`, controls, a leading `-` and `.pub` in key paths | OpenSSH would expand `%` and `${}` after checking the raw path; a `.pub` file is never a private key; a leading `-` could read as an option |
| Unique link names within a machine; URLs keep the 0.1.0 rule | Names identify picker entries; the browser boundary rechecks the same URL rule |
| Validate HTTP/HTTPS scheme, host presence, credentials and port syntax and range | `urlsplit` separates components but is not a full URL validator |
| Reject raw whitespace, controls and backslashes before URL parsing | Parsers can discard controls and browsers can normalize backslashes; rejecting them avoids ambiguous input |
| Fail on the first error with one `ConfigError` type | Callers receive either complete validated data or an actionable failure |
| Use one-based positions and omit supplied values, paths and unknown key names in errors | Locate a problem without exposing private metadata; allowed field names and TOML line and column provide context |

The predicates `is_valid_machine_id`, `is_valid_ssh_alias`, `is_valid_user`,
`is_valid_address`, `is_valid_port` and `is_valid_key_path` are public so the
launch boundary and the edit forms apply exactly the loader's rules.

URL syntax checks do not establish DNS validity, reachability or trust in a
link's contents. Standard HTTP/HTTPS ports, queries, fragments and encoded
path spaces are supported; the original string is retained. All metadata stays
inert until an explicitly requested action uses it. The loader creates and
overwrites nothing, and underlying parser and file exception text is
suppressed.

### Python API

`load_machines(path)` reads UTF-8 TOML, with or without a byte-order mark, and
returns a `list[Machine]` in file order. Absent optional fields are `None`, or
an empty tuple for `addresses` and `links`. `parse_machines(text)` performs
the same parsing and validation on an existing string. Both report problems
through `ConfigError`. Neither uses the data to connect, run commands or open
links. From the repository:

```text
uv run --locked python -c "from pathlib import Path; from ssh_workbench.config import load_machines; print(load_machines(Path('examples/machines.example.toml')))"
```

Parsing checks TOML syntax; validation then checks the values against the
schema. `alias = "--help"` parses as TOML but fails validation at
`machines[1].alias`, because an alias cannot start with a dash. A missing
closing quote is a parsing error instead, reported with a line and column.
Errors identify a field and a one-based position where possible, omit file
paths, supplied values and unknown key names (unknown-field errors list the
allowed fields), and stop at the first problem without partial results.

## Editing and saving

A, E and X open `forms.MachineForm` or `forms.ConfirmDelete` as modal screens.
The form turns its fields into a table (addresses split on commas and spaces,
a port of digits made an integer, one link per line with the last word as the
URL, structured fields stripped) and checks it with `config.validate_machine`,
the loader's per-machine rules, plus a unique-ID check. It shows the first
problem under its field once that field changed or a save was attempted.
Ctrl+S and Escape are priority bindings handled in arrival order, and the form
answers once, so keys typed after a save cannot save twice.

| Part | Rule |
| --- | --- |
| Rows | `_field` builds each row: a `Horizontal.form-field` (`#field-<field>`) holding a 12-cell muted `.form-label` and a `Vertical.form-cell` with the widget, any extra line (`#form-hosts` under the alias) and the error `Static` (`#form-<field>-error`). `MachineForm.-narrow` stacks each label above its cell and the two connection rings. Every input, the `RadioSet`, the checkbox, the `TextArea` and both buttons are `compact=True`, one row each; the inputs and the links box (5 rows) sit on a `$panel` fill. Explanations are placeholders (`online one is used, else the first`, `optional`, `path of the private key, optional`, `one per line: the name, then the URL`); the inputs draw theirs in `$text-muted`, because Textual's own placeholder color is 3.5:1 on the fill |
| Errors | Every error `Static` stays in the tree, `display: none` while its text is empty, so it takes a row only while it shows a problem. When any error's `display` changes, `_validate` schedules `call_after_refresh(self._show_focused_field)`, which scrolls the focused widget's `.form-field` row into view: called directly, the layout has not yet taken the new row (see the Textual 8.2.8 notes). `_show_focused_field` reads the focus when it runs, because a failed save moves the focus to the field with the error after `_validate` has returned; `on_resize` schedules it too, since stacked labels and a lower cap can leave the focused field below the fields' last row |
| Message | `FormMessage` (`#form-message`) takes a row only while it has text; its `update` calls `_cap_fields` |
| Height | The frame is `height: auto; max-height: 90%`. `_cap_fields` sets `#form-fields.styles.max_height` to 90% of the screen height less the border, the button row and the message's rows, so only the fields scroll and the buttons stay the last row; it runs on mount, on resize and from `FormMessage.update`. No CSS-only arrangement gave this; it is the pattern of `MachinePanes.cap_list` |
| Focus | The focused input, radio set, checkbox and links box get `border-left: outer $primary` (`!important`, over the compact widgets' `border: none !important`) with one cell less left padding, so a `▌` shows and the text does not move |
| Buttons | `Button(Content("^s save"))` and `Button(Content("esc cancel"))`: `Content`, because a plain-string label is parsed as markup. Save is filled with `$primary`. Textual's `Button` binds only Enter, so Space does not press them |

The form hands a valid machine to the app, which calls
`store.save_machines(path, machines, expected_text)`:

| Step | Detail |
| --- | --- |
| Outside change | The current text is read the same way as when loading. If it differs from the text loaded (or the file appeared or vanished), `FileChangedError` stops the save. The app reloads the file and keeps the form open with a message; an invalid file is reported and nothing changes |
| Unchanged | When the new text equals the current text, nothing is written |
| Read-only | A file the user made read-only is refused with "permission denied" before anything is written, on POSIX as on Windows |
| Backup | The previous bytes go to `machines.toml.bak`, written like the file itself but with the default mode, so a read-only original never makes the backup read-only |
| Write | `config.format_machines` produces schema 2 TOML in a fixed layout, escaping every control character. The bytes go to a temporary file in the same folder, are flushed and fsynced, take the old file's mode on POSIX, and `os.replace` puts them in place. On Windows the mode is not copied, because it is only the read-only flag |
| Failure | The temporary file is made writable and removed, and a `SaveError` names only the reason, never the path |

A text comparison catches edits that keep the modification time, such as some
synced folders. Saving drops comments and hand formatting; when the loaded
text differs from `format_machines` of the loaded machines, the form's first
Ctrl+S says so and the second saves, and the delete question repeats the
warning. `parse_machines(format_machines(m)) == m` is tested for every record
shape.

The add form lists literal `Host` names from `sshconfig.host_names`. It reads
`config` in the SSH folder (`SSH_WORKBENCH_SSH_DIR` when absolute, else
`~/.ssh`) and follows `Include` lines: relative names from that folder, `~`
meaning its parent, globs in sorted order, up to OpenSSH's depth of 16, each
file once and at most 1 MB. A line ends only at a line feed, as in OpenSSH,
never at a carriage return or a Unicode line separator. Only `Host` and
`Include` keywords are interpreted; names with `*`, `?` or `!`, or that fail the alias rule, are
skipped. An Include target whose own name, or whose resolved name when it is
a symbolic link, matches `id_*`, `*.pub`, `*.pem`, `*.ppk`, `*.key`,
`known_hosts*` or `authorized_keys*`, ignoring case, is never opened. The rule
goes by name only: a key file with an ordinary name that a glob `Include`
matches, or a hard link to a key, is read like any Include target. Unreadable
files are skipped silently, because the names are only suggestions.

## Live status

The app checks only when given a checker: the CLI passes
`status.StatusChecker`, and tests pass fakes with the same two methods, so
every other test stays offline. With a checker the app runs a round on mount
and on R that also resolves aliases, and a round without resolving every
`STATUS_INTERVAL` (30 s) and after each save:

| Step | Detail |
| --- | --- |
| Round | Each machine becomes Checking and gets one daemon thread, as the link worker does (in a resolving round, alias machines only after the [rename review](#rename-detection)), so quitting never waits for a check stuck on DNS or a dropped connection. In a round without resolving, an alias with no `ssh -G` answer gets no thread and reads `can't check · press R to resolve this alias`. Results come back through `post_message` as `StatusFinished`; a status from an older round, or for a machine no longer listed, is dropped |
| Save during a resolving round | The round a save starts leaves the aliases that the startup or R review, or its `ssh -G`, still has to answer Checking, with no check of their own. The review and every `ssh -G` answer still apply whatever their round: R waits for all of them, so they always belong to the latest startup or R round. A late answer starts the port check of the machines still waiting for that alias; an alias the save added or changed waits for R |
| Direct machine | `check_machine` tries the addresses in listed order on the machine's port (22 when unset) and stops at the first that answers |
| Alias machine | `resolve_alias` runs `[ssh, "-G", "--", alias]` without a shell, with standard input closed, standard output captured, standard error discarded and a 10 s timeout; with `SSH_WORKBENCH_SSH_DIR` set it adds `-F <dir>/config`. It runs detached from the terminal (`CREATE_NO_WINDOW` on Windows, a new session on POSIX), so a `Match exec` command cannot draw over the screen. Only `hostname`, `user`, `port`, `proxyjump`, `proxycommand`, `identityfile` and `identitiesonly` are read, the last two for key setup; the host and user are never displayed. A proxied alias is Can't check, because a direct port test would say nothing about the real route |
| Port check | `port_open` opens a TCP connection with a 3 s timeout and closes it at once; any `OSError` or `UnicodeError` is offline. The IDNA codec raises `UnicodeError` for a host name with an empty or over-long label, which `ssh -G` can print, before any lookup |
| Timer rounds | Reuse the saved `ssh -G` answers. An alias added or changed since the last resolve stays Can't check until R, because `ssh -G` evaluates `Match exec` lines; Workbench runs it only at startup and on R. A timer round is skipped while the current round still reviews aliases or has a check that hasn't reported, so a check slower than the interval still shows its result |
| R | Dimmed while a review or resolving check of any round, one a save replaced included, is still running, so R never starts a second set of `ssh -G` runs beside them; K's own `ssh -G` is not counted |
| Teardown | Timer rounds, animation ticks, status and link results and a pending rebuild do nothing once `App.is_running` is False: when Pilot's `run_test` tears the app down, Textual removes the screens while app timers and messages still run. A normal exit stops both first |
| Connect | A direct machine connects to the address its latest status found online, else the first listed |

`StatusSymbol` is a small widget, not a `Static`, so the name `Static` in a
row stays the first one. Each state has its own shape (`▖`, `●`, `○`, `◇`,
`×`, `·`) and a word in the details' `status` row; color classes come on top. A 0.2 s
timer turns only the checking spinner, through `▖▘▝▗`; nothing else moves.
The timer does nothing when `App.animation_level` is `none`
(`TEXTUAL_ANIMATIONS=none`), so the spinner stays at `▖`.

## Rename detection

A resolving round (startup and R) with alias machines first starts one daemon
thread, before any alias is resolved. It loads the state file on the first
review, reads `sshconfig.host_names` and runs `aliases.review`, which needs
`ssh -G` only for names that could replace a missing alias. The app receives
`AliasesReviewed` and starts a resolving check for every alias that is not
missing. Missing ones become `State.NOT_FOUND` (`×`) with no `ssh -G` or port
check, and timer rounds keep them so. A failed review lets the round check
every alias not already missing; an alias the state file lists as missing
(`baselines`) stays missing, while one that vanished since the last run
cannot be told apart and is still checked. Timer rounds wait while a startup
or R round is still reviewing or resolving, and a save in that time keeps its
answers (see [Live status](#live-status)).

| Item | Rule |
| --- | --- |
| State file | `aliases.state_path`: `<stem>.state.<computer>.json` next to the machine file, with characters other than letters, digits, `.`, `_` and `-` in `platform.node()` replaced by `_`, so computers sharing a synced machine file keep separate states. JSON with `version` 1, the computer, `host_names`, per alias `host`, `user` and `port`, and `baselines`. Written through `store.replace_atomically` once the round's aliases have reported, only when its text changed and the machine file exists; an `OSError` is ignored, because the file is a cache |
| Reading | More than 1 MB, undecodable or invalid JSON, another version or computer, an invalid alias name, an empty host, a port outside 1-65535 or a bool, or any missing or extra key means no state. A machine file in a synced folder is shared by computers with different SSH configs, so one computer's names must not mark another's aliases missing |
| Missing | An alias recorded while it was a literal `Host` name and not listed now. Matching is exact: OpenSSH 10.5p1 and Windows OpenSSH 9.5p2 apply `Host lab-box` to `lab-box` but not to `LAB-BOX`. The record stays while the alias is missing, so Alias not found survives restarts |
| Offer | The first review that misses an alias stores the `Host` names of the review before it, when the alias was still listed, as its baseline. Each review then resolves the names not in the baseline, and the one that resolves to the same host, user and port is offered, so an offer can appear after an ambiguous or unresolved review. A name offered to two missing aliases is offered to neither |
| Form save | Saving a machine from the form (A or E) with a missing alias forgets that alias's record and baseline: the user kept it on purpose, for example after moving it into a pattern. Its status then waits for R. Saved while an R review runs, it stays kept when that review reports, and that R round resolves it |
| Keys | `check_action` hides C for a missing alias and hides U unless the selected machine has an offer, so the footer keeps at most nine keys, `?` included. U saves only the selected machine, through `_save` with the forms' rewrite warning (a second U) and outside-change reload |
| Marker | After a review, an alias that is neither listed nor missing gets ` (not in your SSH config)` after it in the details' `connect` row, in the error color; it still connects |

## Exported aliases

`Machine.export_alias` (a TOML boolean, direct machines only, written only
when true) marks a machine for Workbench's own SSH config file. `_save` calls
`exports.write_exports` after every successful save of the machine file, and
`_rebuild` shows any `ExportError` after the save's own message.

| Item | Rule |
| --- | --- |
| Generated file | `ssh-workbench.config` in `ssh_folder()`: a header naming the machine file it comes from, then per exported machine `Host <id>`, `HostName <first address>`, `User` and `Port` when set, `HostKeyAlias <id>`, and `IdentityFile "<key>"` with `IdentitiesOnly yes` when it has a key. The key uses `/` for `\`, and `%` is doubled, though the loader already refuses `%`; a quote or control character raises `ExportError`. When the file names another machine file, `write_exports` leaves it alone and raises `ExportError` if this machine file has exports, so one SSH folder serves several machine files without either erasing the other's exports. Created only once something is exported, then rewritten at every save, atomically, `600` on POSIX |
| Include check | `exports.include_present`: after a leading byte-order mark, an `Include` keyword, any case, before the first `Host` or `Match`, naming `ssh-workbench.config` or a path ending in it. A commented line or one inside a block does not count. A line ends only at a line feed, as in OpenSSH |
| Insert | `exports.add_include`: back up the config to `config.ssh-workbench.bak`, then write `Include ssh-workbench.config` plus the file's own newline (`\r\n` when it has any) before everything, after a UTF-8 BOM if present, keeping every other byte and the POSIX mode. A missing config is created with the line, `600` on POSIX. A config that is a link or read-only is refused with the line to add by hand |
| Prompt | After a form save of an exported machine whose generated file was written, once the browser is the active screen, `ConfirmInclude` shows the line unless it is present or N was answered this session. Y inserts it; N is remembered until the app restarts |
| Conflicts | The form and the rename review read `sshconfig.host_names(folder, skip=<generated file>)`, so only the user's own `Host` names count; the form refuses an exported ID among them |

Exported machines still connect directly. `ssh -F <generated file> -G <id>`
with OpenSSH 10.5p1 and Windows OpenSSH 9.5p2 read the generated block,
including a quoted key path with a space; a relative `Include` in a `-F` file
would resolve against the real `~/.ssh`, so checks never pass one.

## Key setup

K opens `forms.KeySetup` with `KeyChoice` entries and returns a `KeyPlan`. For
an alias the app first runs `ssh -G` in a daemon thread, the one moment
besides startup and R that it may, to learn the alias's `identityfile` and
`identitiesonly`. The answer opens the picker only if nothing happened since
K: any screen change (`screen_change_signal`), terminal handoff
(`app_suspend_signal`) or move to another machine drops the wait, the
answer must come from the latest lookup (each carries a number), and the
selected machine must still equal the one K was pressed on. A second K on
that machine while it waits says so in the result line; K after a dropped
wait looks up again. The three steps then run in one `ssh_handoff` and
`_hand_off`, as for C, each through `ssh.run_native` with the terminal's own
input and output, and a printed `SSH Workbench:` line before each. A nonzero
status stops the steps.

| Item | Rule |
| --- | --- |
| Choices | A direct machine's own `key`, whose `.pub` must be valid or K reports `keys.read_public_key`'s message and opens nothing; otherwise the alias's configured keys that have a valid `.pub` (with `~` as the SSH folder's parent, and a configured `x.pub` read as key `x`, as OpenSSH uses it to pick the agent's key; when the config names a key only by its `.pub`, a failed login test adds that this works only through an agent, with the `IdentityFile` line for the key itself), the folder's valid `.pub` files by name, and `id_ed25519_<id>` unless that name exists. `keys.public_key_files` reads `.pub` files only. Configured keys whose private file exists (`Path.is_file`, never opened) but whose `.pub` is missing or not valid are named under the list, "Not listed: …". With no choice at all, K says "No key to offer: …" in the result line, followed by that sentence, and opens no picker |
| Picker | `#key-setup` (a `.frame`) holds `VerticalScroll#key-body` and the docked hint row `#key-help`. The body holds the intro, `#key-note` (`$warning`), the "Key" label, `OptionList#key-choices` (at most 8 rows), "Not listed" when there is one, the "Target system" label and `RadioSet#key-system` with two `Ring`s. The note's last row, or the empty note itself (class `-empty`, one row), is the blank row above "Key"; a top margin gives the one above "Target system". The frame may use the whole height (`max-height: 100%`), so at 60x20 a note and the "Not listed" line fit in 20 rows without scrolling; on a smaller screen the body scrolls under the hint row. Both lists are borderless and `width: 1fr`: with `width: auto` a key label wider than the body was cut off instead of wrapping, and the radio set ignored the body's scrollbar column, so the body scrolled sideways by one cell at 40x16. The frame therefore sits at its width cap even for one short key. Each option's prompt is `marked(label, on)`; the highlight handler replaces the old and new prompts with `replace_option_prompt_at_index`. When the body's content changes height, as when a note grows above the keys, `_body_changed` scrolls whichever of the two lists has the focus back into view |
| Public key | `keys.parse_public_key`: one line of at most 16 KiB with no control characters; a known type; strict base64 whose length-prefixed strings use every byte and start with the same type. A comment outside `[A-Za-z0-9._@+-]` words, or longer than 100 characters, is dropped |
| Create | `ssh-keygen -t ed25519 -f <path> -C ssh-workbench-<id>`, where the file is `id_ed25519_<id>` with dashes turned into underscores; `ssh-keygen` is found like `ssh` on absolute PATH entries, and a lookup error becomes a launch error inside the handoff |
| POSIX install | `exec sh -c '<script>'`, so any login shell runs it (`scripts/check_shells.py` checks bash, dash, zsh, fish and tcsh): `umask 077`, create `~/.ssh` and `authorized_keys`, `chmod 700`/`600`, and append the key line unless `grep -qF` finds its base64 on a line whose first non-blank character is not `#` (both greps with `LC_ALL=C`, so lines with non-UTF-8 bytes still count), adding a newline first unless the last byte is one (`tail -c 1 | wc -l`, so a final NUL byte is not taken for a newline). GNU grep takes a file with a NUL byte for binary, so there the key is appended again. The script holds no single quote and no `!`; the key line sits in double quotes |
| Windows install | `powershell -NoProfile -NonInteractive -EncodedCommand <UTF-16LE base64>`, so cmd.exe and PowerShell default shells run the same script. Without a console, PowerShell writes progress records and errors to the terminal as CLIXML, so `$ProgressPreference = 'SilentlyContinue'` switches progress off and a `trap` prints any error as one line, `SSH Workbench: the install stopped with an error: <message>` with line breaks folded into spaces, and exits 1. The result line is printed last, after the administrator ACL step, so a failed ACL step shows only the error: sshd ignores that file. The script holds no comment lines, which a test checks. Comment lines are skipped when looking for the key. An identity whose claims include `S-1-5-32-544` (deny-only included) uses `%ProgramData%\ssh\administrators_authorized_keys`, then gets an ACL with only FullControl for `S-1-5-32-544` and `S-1-5-18`, inheritance removed, checked by reading it back; others use `%USERPROFILE%\.ssh\authorized_keys` |
| Windows command length | Windows sshd runs a command as `"c:\windows\system32\cmd.exe" /c "<command>"`, and cmd.exe takes a command line of at most 8191 characters, so the command may have 8156. A key that would make it longer, an RSA key over 5816 bits with a 100-character comment or over 6416 bits with none, is refused before the handoff; a 4096-bit RSA key fits |
| Install arguments | `ssh.install_arguments`: `RemoteCommand=none`, since SSH refuses a command next to an alias's own `RemoteCommand`; the connect arguments without `-i`, since the new key is not installed yet; then the command after the destination |
| Login test | `ssh.login_test_arguments`: `PreferredAuthentications=publickey`, `PasswordAuthentication=no`, `KbdInteractiveAuthentication=no`, `ControlPath=none` so a connection the install left open can't skip authentication, `RemoteCommand=none`, the connect arguments (a direct machine with the chosen key and `IdentitiesOnly=yes`), then `exit`. No `BatchMode`, so a passphrase key works |
| Afterwards | A direct machine's chosen key is saved through `_save` once its login test passes, as `~/.ssh/<name>` in the real SSH folder or an absolute path; otherwise the result says it was not saved. For an alias, a key its config does not name carries the `IdentityFile` line in the picker and in the test's result, passing or failing |
| Interruption | A step is interrupted when its status is one `ssh.interrupted` names (a POSIX child killed by SIGINT, 0xC000013A or 0xFFFFFFFF), or when `ssh.ctrl_c_count()`, which the shield raises for each Ctrl+C, changed since just before the handoff: Windows ssh can exit 0 after Ctrl+C. Once it changed, no later step starts. Windows runs the parent's handler on a thread of its own, which can lose the race with a child's exit, so the count is read again once the terminal is handed back, and a passing test then reads as interrupted. The result names the step: "Key setup interrupted while creating the key; nothing was installed." (before or during ssh-keygen), "Key setup interrupted before the install; nothing was installed." or "Key setup interrupted during the install; login was not tested."; the login test, "The key was installed, but the login test was interrupted." A `KeyboardInterrupt` from a step counts as that step's interruption. ssh-keygen's passphrase prompt on Windows takes Ctrl+C as a key, so the shield never sees it there; SSH's own prompts are unchecked. Connect reports statuses as they are |

## Native SSH boundary

`ssh_workbench.ssh.launch_ssh(machine, address=None)` is synchronous and runs
on the main thread. `ssh_arguments(machine, address)` first rechecks the
machine with the loader's own predicates, before executable lookup:

| Machine | Arguments after the executable |
| --- | --- |
| Alias | `--`, alias |
| Direct | `-o HostKeyAlias=<id>`, then `-l <user>`, `-p <port>` and `-i <key> -o IdentitiesOnly=yes` when set, then `--` and the address |

The address defaults to the first listed one and must be one of the machine's
addresses. `--` ends option parsing as a second safeguard behind validation;
Windows OpenSSH 9.5p2 and portable OpenSSH 10.5p1 accept it before hostname,
IPv4 and IPv6 destinations, and still refuse `-- -oProxyCommand=x` as an
invalid hostname. `HostKeyAlias` checks one `known_hosts` entry per machine,
whichever address is used. A key starting with `~/` or `~\` is expanded with
`Path.home()`, splitting the rest on either separator, because OpenSSH expands
only `~/`; the rules keep that rest inside the home folder: no second root, no
part that Windows reads as a drive (`D:name`, where `Path.joinpath` starts
again), and no `..`, `.` or empty part. Other keys pass unchanged, and a key
that names only a root in either system's reading, such as `/`, `C:\`,
`\\server\share\` or `//server/share` (a UNC root on Windows), is rejected,
as is one that ends in `..`, which names a folder.
OpenSSH checks that the raw `-i` path exists before expanding `%` and `${}`
codes, so the rules reject those characters rather than escaping them.
Workbench never opens the key file.

| Step | Rule |
| --- | --- |
| Lookup | `shutil.which` finds `ssh.exe` on Windows or `ssh` elsewhere, explicitly an executable rather than a batch file. On Windows, `shutil.which` checks the current directory before `PATH` unless `NoDefaultCurrentDirectoryInExePath` is set, and a relative `PATH` entry has the same effect anywhere, so a relative result is discarded and only absolute `PATH` entries are searched: an `ssh.exe` in the launch folder never runs |
| Process | The absolute path and the arguments form the entire argument list. `subprocess.run` uses `shell=False`, `check=False` and inherited stdin, stdout and stderr. No timeout, pipe, new process group or new session interferes with native SSH's terminal behavior |
| Errors | Missing executables and OS launch errors become sanitized `SSHLaunchError` messages. A started client's integer return code is returned unchanged, including nonzero or negative signal statuses. Output, authentication and SSH configuration belong to the native client |
| SIGINT shield | `ssh_handoff` installs a callable SIGINT handler in the parent and restores the exact prior handler in `finally`. The app uses it across suspension, lookup, child execution and resumption; the standalone launcher also uses it, nesting safely inside the app's guard. This shields Textual's asyncio task even during slow executable lookup or driver transitions. The child receives normal Ctrl+C behavior: `SIG_IGN` could make the child inherit ignored interrupts. SSH can handle Ctrl+C and keep running, so the parent waits for the child to exit rather than treating Ctrl+C as an exit |

The app has one Connect action, bound to C and shown in the footer. It
requires a selection and guards against reentrant launches. C and K's steps
share one handoff, `_hand_off(steps, unsupported)`: it sets the launch guard,
runs `steps` inside `App.suspend()` and returns its result. Each caller's
`steps` catches its expected errors and `KeyboardInterrupt` **inside** the
suspension block: installed Textual 8.2.8 resumes after a bare `yield`,
without a `finally`, so an escaping exception would skip restoration.
`SuspendNotSupported` is handled outside the block without launching a
process and returns `unsupported`. Afterward the selection and details scroll
remain intact, focus returns to the list, the launch guard clears and a
literal status message naming the machine appears below the panes, with
neutral retry guidance after a nonzero exit or an interruption.

Headless tests keep the installed `App.suspend` implementation and substitute
only the driver's terminal methods to assert suspend, launch and resume
ordering. `scripts/check_terminal.py` replaces resolution and process
invocation with fixed local Python children and exercises the real terminal
handoff, including a child that continues after Ctrl+C, without SSH. Its
results are platform-specific; see [testing](testing.md#terminal-handoff-scriptscheck_terminalpy).

## Browser boundary

`links.open_link(url)` returns one `LinkResult`: missing, invalid,
unavailable, failed or accepted. It reuses `config.validate_http_url`, the
loader's own check, so no lookup, process or browser action occurs for invalid
input. Accepted URLs remain exact data: no query or fragment normalization,
fetching, redirect handling or page-existence check.

| Platform | Dispatch |
| --- | --- |
| Windows | `os.startfile(url)` dispatches through the URL association, as Python's `webbrowser.WindowsDefault` does |
| Linux with `DISPLAY` or `WAYLAND_DISPLAY` | The desktop helper `gio` comes only from an absolute `PATH` entry, through the lookup SSH uses: a relative `shutil.which("gio")` result is discarded and only the absolute entries are searched, so a relative `PATH` entry never yields a `gio`. Then `subprocess.run([executable, "open", "--", url], shell=False, check=False, ...)` waits for its dispatch result. All three streams use `DEVNULL` and the helper starts a separate session. A zero status is acceptance, not page loading |
| Others, or Linux without a desktop or GIO | Unavailable |

OS errors become safe results; no exception text or helper output is shown. No
browser executable, flags or commands come from metadata. Generic
`webbrowser.open` and `xdg-open` are deliberately avoided because they can
fall back to text browsers. There are no `BROWSER` overrides, automatic
retries, system preference changes or forwarding to a terminal client.
Dispatch uses the environment running Workbench, including its browser
associations; the app cannot inspect external page state.

O opens a machine's only link directly. With several links it pushes
`LinkPicker`, a `WorkbenchModal` with the machine's name docked at the top,
the hint row docked at the bottom and `LinkOptions` between them, an
`OptionList` whose options are two or more lines from `link_prompt`: the name
after the marker cell, then the URL in `$text-muted`, indented three cells
and wrapped by `wrap_url` (the details' break rule) so every character stays
visible. `LinkOptions.get_content_width` reports the unwrapped width, so the
wrapping never feeds back into the frame's width, and `on_resize` rebuilds
the prompts for `size.width - 1` when that width changes, keeping the
highlight: the scrollbar's column narrows the list without a resize, and
Textual would rewrap a URL piece to column 0. `mark` moves the `▌` marker.
Enter dismisses it with the highlighted link and Escape with none. Textual's
modal binding chain hides the app's bindings, so C and O cannot run while it
is open; the picker repeats Q and Ctrl+Q so quitting still works. The chosen
link becomes a frozen `LinkRequest` holding the machine, the `Link` and the
one-based list position.

| Worker rule | Detail |
| --- | --- |
| One daemon thread | Calls the boundary; repeated actions get a pending message without opening a picker or starting another request. Installed Textual 8.2.8 thread workers use asyncio's default executor, whose shutdown can wait for blocked calls; the daemon avoids that quit delay |
| Messages | The thread communicates only through Textual's thread-safe `post_message`. The event handler alone updates UI state, accepts only the current request identity, and never restores selection or focus |
| Layout | Link results go to the result line's own `#link-status` slot, so a completion cannot overwrite the SSH status in `#connection-status`; the newer of the two shows first. A result can grow the line from one row to three (two under 24 rows), which shortens the panes. The message ends `Machine N: <id>`, so a long ID is cut with an ellipsis after the machine number; a test keeps `Machine 2:` in view with a 400-character ID at 60x20 and 60x24 |
| Shutdown | Unmount sets a thread-safe shutdown event and clears the request. The thread checks it before dispatch and before posting; closed-loop posting errors are discarded. A dispatch already past the check may still run. Quitting does not wait for the daemon, cancel an OS request, kill the helper or close a browser. Browser actions install no signal handlers and do not suspend Textual |

`scripts/check_links.py` supplies fictional cases, stubs OS dispatch and
guards other execution and network entry points; it never opens a real
browser or runs SSH. Its standalone entry point installs all guards before
constructing the app and keeps them until process exit, including after a
normal return or an exception: scoped teardown could restore a real opener
while a delayed daemon still runs. Importing the module installs nothing.
Isolated child tests hold a worker before dispatch, unwind the entry point,
then release it into the still-active fixture guards.

## Packaging

`uv build` builds the source archive and wheel. The package check installs the
wheel and the locked runtime dependencies in a disposable environment outside
the checkout, where it checks help, version, missing-configuration errors and
the loader. The checks that import the installed package live in
`scripts/package_smoke.py`; each run starts with isolation and module-path
assertions, and Python `-I` with `PYTHONPATH` deliberately naming the checkout
proves the wheel is imported.

The smoke checks substitute the terminal-run boundary with Textual's headless
pilot to exercise CLI loading, initial selection, navigation and quit at
80x24. Common process, connection and browser entry points fail them if
called. During Connect checks, only executable resolution and the process
runner are substituted, so installed suspension code exercises success,
nonzero exit, launch error and interruption. Link checks replace the opener
and exercise outcomes from both panes. Separate isolated processes verify that
Q and Ctrl+Q exit with a permanently blocked opener. The package check does
not establish native terminal behavior or launch real SSH.

## Security and privacy

Native SSH handles credentials, agents, the user's SSH configuration and
host-key checks. Workbench does not store passwords or private keys, parse
private keys or disable host-key verification. Tests never read real SSH files
or reach real hosts; the suite points `SSH_WORKBENCH_SSH_DIR`, `APPDATA` and
`XDG_CONFIG_HOME` at an empty folder.

0.2.0 deliberately replaced four 0.1.0 rules; these are the rules now:

| 0.1.0 rule | Now |
| --- | --- |
| Never writes configuration | Writes its own machine file and `.bak` copy, only from A, E, X, U or K, with the change check and atomic replace above, and its alias state file next to them. For exported machines it writes its own `ssh-workbench.config` in the SSH folder, and adds one `Include` line at the top of the user's SSH config only after Y, with a backup first; it never changes any other line of that config |
| No network I/O of its own | TCP port checks for status only: a DNS lookup for a host name, then one connection per checked address to its SSH port, closed without sending data; no ICMP. Tests substitute `socket.create_connection` and the `ssh -G` process |
| No remote commands | Exactly two built-in remote actions, both in the handed-off terminal: the key-install command and `exit` for the public-key-only login test. Their only variable part is a validated public key line; no command text comes from the machine file |
| Never reads SSH configuration | Lists and reads `.pub` files in the SSH folder for key setup, never a private key. Reads `Host` and `Include` lines of the user's SSH config to suggest aliases, and runs `ssh -G` for alias machines, and for new `Host` names that could replace a missing alias, at startup, on R and at key setup, which evaluates the whole config including `Match exec`; only `hostname`, `user`, `port`, `identityfile`, `identitiesonly`, `proxyjump` and `proxycommand` are read from its output. Never opens an included file named like a key, `known_hosts` or `authorized_keys`, and changes the SSH config only by the one confirmed `Include` line |

| Area | Rule for every change |
| --- | --- |
| Subprocesses | Validate aliases, users, addresses, ports and key paths as data; use an argument list with a resolved executable and `shell=False`. Reject values that could be flags, commands or several arguments, revalidate them at the boundary, and put `--` before the destination. Never build shell command strings from machine data or accept SSH flags or remote commands from configuration. `HostKeyAlias` changes where SSH records a host key, never whether it checks one |
| Metadata | Untrusted input: display it as plain text, report validation errors without dumping file contents, and validate URL schemes before opening links. Opening a URL or connecting to a host follows an explicit user action. Never log secrets or raw authentication output |
| Repository | Fictional fixtures and temporary files for tests. Private configuration, inventories and machine-specific notes stay in ignored `.local/`; review every staged file, because ignore rules are only one boundary. Committed docs use portable relative links and no private vault or lab paths |

## Sources

### Documentation

| Topic | Source |
| --- | --- |
| TOML parsing and errors | [Python tomllib](https://docs.python.org/3.14/library/tomllib.html), [TOML 1.0 basic strings](https://toml.io/en/v1.0.0#string) |
| URL parsing limits | [Python urllib.parse security](https://docs.python.org/3.14/library/urllib.parse.html#url-parsing-security) |
| Processes and signals | [subprocess](https://docs.python.org/3.14/library/subprocess.html), [subprocess.run timeouts](https://docs.python.org/3.14/library/subprocess.html#subprocess.run), [signal](https://docs.python.org/3.14/library/signal.html) |
| Windows console | [Console handler inheritance](https://learn.microsoft.com/en-us/windows/console/setconsolectrlhandler), [Ctrl+C delivery](https://learn.microsoft.com/en-us/windows/console/ctrl-c-and-ctrl-break-signals) |
| Browser dispatch | [Python webbrowser](https://docs.python.org/3.14/library/webbrowser.html), [os.startfile](https://docs.python.org/3.14/library/os.html#os.startfile), [GIO open](https://github.com/GNOME/glib/blob/main/gio/gio-tool-open.c) |
| Files | [os.replace](https://docs.python.org/3.14/library/os.html#os.replace), [tempfile.mkstemp](https://docs.python.org/3.14/library/tempfile.html#tempfile.mkstemp), [json](https://docs.python.org/3.14/library/json.html), [platform.node](https://docs.python.org/3.14/library/platform.html#platform.node) |
| Network | [socket.create_connection](https://docs.python.org/3.14/library/socket.html#socket.create_connection) |
| OpenSSH | [ssh(1)](https://man.openbsd.org/ssh) (`-l`, `-p`, `-i`, `-o`, `-G`), [ssh_config(5)](https://man.openbsd.org/ssh_config) (`Host` patterns, `Include`, first obtained value wins, `%` tokens in `IdentityFile`, `HostKeyAlias`, `IdentitiesOnly`, `PreferredAuthentications`, `ProxyJump`, `ProxyCommand`, `Match exec`) |
| Windows OpenSSH | [Key-based authentication](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement) (updated 2026-04-21), [server configuration](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh-server-configuration): `administrators_authorized_keys`, its ACL, SIDs for localized group names, cmd.exe as the default shell, ssh-agent disabled by default |
| PowerShell | [`-EncodedCommand`](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_powershell_exe) |
| Textual | [App lifecycle](https://textual.textualize.io/guide/app/), [testing](https://textual.textualize.io/guide/testing/), [ListView](https://textual.textualize.io/widgets/list_view/), [Static](https://textual.textualize.io/widgets/static/), [suspend](https://textual.textualize.io/api/app/#textual.app.App.suspend), [workers](https://textual.textualize.io/guide/workers/), [screens](https://textual.textualize.io/guide/screens/), [OptionList](https://textual.textualize.io/widgets/option_list/), [animation](https://textual.textualize.io/guide/animation/) |
| uv | [Build backend and src layout](https://docs.astral.sh/uv/concepts/build-backend/), [GitHub Actions](https://docs.astral.sh/uv/guides/integration/github/) |
| Python releases | [3.14.10 release](https://www.python.org/downloads/release/python-31410/), [3.14.10 changelog](https://docs.python.org/release/3.14.10/whatsnew/changelog.html), which also lists 3.14.8 and 3.14.9 |

### Installed source and local runs

These findings are version-specific. Check them again when the version
changes.

| Version | Finding |
| --- | --- |
| Textual 8.2.8 | `App.suspend` resumes after a bare `yield` without a `finally`; standard output goes to the real terminal while suspended. The Windows and Linux drivers were read for exceptional restoration and signal handling (reading the Linux driver is not a Linux terminal test) |
| Textual 8.2.8 | Thread workers use asyncio's default executor (`loop.run_in_executor(None, ...)`), so cancelling one does not stop a blocked opener and can delay interpreter shutdown |
| Textual 8.2.8 | `check_action` returning False hides a binding and stops it running; returning None dims it. Modal screens hide the app's bindings. Priority bindings in modal screens are handled in arrival order |
| Textual 8.2.8 | `Widget.recompose` rebuilds one container, `App.recompose` the active screen. `Screen.set_focus` on an inactive screen, `RadioSet` (Space and Enter toggle), `TextArea`, `SuggestFromList`, `Checkbox` (`Changed`, a one-line label) and `OptionList` highlighting were read before use |
| Textual 8.2.8 | `Vertical` defaults to `height: 1fr`, which squeezed the form's connection fields until they got `height: auto` |
| Textual 8.2.8 | `set_interval`, `animation_level`, the compact `Footer`, and the `_animate` attribute that a subclass must not reuse; every private name on the app was checked against Textual's |
| Textual 8.2.8 | List selection events, focus, literal rendering and the details pane's scrolling bindings |
| Textual 8.2.8 | `scroll_to`, `scroll_home` and `scroll_end` without `immediate=True` run when the screen is next idle, so a pending refresh, such as one `Static.update` asks for, paints its frame first. `Pilot.press` waits for queued messages and for the process to look idle, not for a screen refresh |
| Textual 8.2.8 | `Screen._on_resize` sets the breakpoint classes from the screen's own `HORIZONTAL_BREAKPOINTS` and `VERTICAL_BREAKPOINTS` where it sets them, else from the app's: `WorkbenchModal` sets only horizontal ones, so a modal reads `-narrow`, `-normal` or `-large` and keeps the app's `-short` and `-tall`, also after a live resize; a browser resized behind an open form still had the right classes when the form closed, headless, in Windows Terminal and in Ghostty. `Theme` takes design variables (`border`, `border-blurred`, `footer-*`, `block-cursor-*`) and new ones the CSS can use (`divider`, `divider-focus`); `Content.assemble` keeps `$variable` styles as spans |
| Textual 8.2.8 | `ColorSystem` derives `text-muted` as `auto 60%`, which is resolved against a background only while drawing; a `text-muted` entry in `Theme.variables` overrides the derived value, so the theme's solid color is what the contrast test measures |
| Textual 8.2.8 | `Footer.compose` sets an inline `grid_size_columns` equal to the number of keys on every recompose, and the footer recomposes on every bindings change, so a subclass sets its own count after `super().compose()`; the footer's own layout is horizontal until CSS makes it a grid. The compact `FooterKey` has `margin-right: 1`, which `grid-columns: auto` does not count; `grid-gutter: 0 2` gives the two-space gap |
| Textual 8.2.8 | `HelpPanel` defaults to `split: right; width: 33%`. Split on the screen it shrank the footer to 50 columns at 80x24 and clipped R and Q; overlaid on the screen it covered the footer's right end. Mounted inside `#panes` on a `help` layer, it covers only the panes. `KeyPanel` is a `VerticalScroll` that cannot take the focus, whose `BindingsTable` lists `screen.active_bindings` and skips only `system=True` bindings. `?` arrives as the key `question_mark` |
| Textual 8.2.8 | Lower breakpoint bounds are inclusive, and one class per axis applies. A container's arrangement cache is not cleared when only its own `layout` changes, so the first paint under 60 columns reuses the side-by-side arrangement until a child's refresh clears it. In Ghostty the side-by-side layout showed for about 100 ms when starting at 51x24, and in one capture (captures 50 ms apart) on a live resize from 80 to 50 columns ([validation](validation.md#tui-overhaul-task-28-2026-11-09)) |
| Textual 8.2.8 | A widget's `height` includes its border, so a one-line label with a bottom border needs `height: 2`. `max-width` caps a `%` or `fr` width and the sibling takes the rest. `%` heights resolve against the parent and `vh` against the screen. A `ListView` with `height: auto` never scrolls. `max-height` clips without an ellipsis, so the result slots wrap and cut their text with `Content.wrap` and `Content.truncate(width, ellipsis=True)`. An empty `Static` with `height: auto` is one row |
| Textual 8.2.8 | `Binding.make_bindings` splits `"c,C"` into bindings with the same `show` and `priority`; `Footer.compose` groups by action and shows the first key; the parser names Shift+C and Caps Lock+C `C` (in kitty mode, flags 1\|8\|16, Shift is dropped when the text is printable and the Caps Lock bit is ignored; without flag 16 there is no text, and Textual would name the key `shift+c`) |
| Textual 8.2.8 | A highlighted `ListItem`'s band covers the whole row, column 0 included: `block-cursor-background` and `block-cursor-foreground` while the list has the focus, the `block-cursor-blurred-` pair otherwise. `ListView:focus` tints only the unselected rows' surface (`#161B24` becomes `#1F242D`), never the band. The cursor's bold reaches every child of the row, and `text-style: none` on a child does not undo it; a child with its own `color` keeps it on the band. Theme colors can resolve one step off (`#F18087` as `#F08087`), so contrast tests read `app.get_css_variables()` |
| Textual 8.2.8 | A widget's `auto` width follows a changed text only with `reactive(..., layout=True)` or `refresh(layout=True)`. Percent widths of a row's children resolve against the row's `Horizontal`. A header `Horizontal` lines up with the rows only when its lead is a fixed-width child, not padding, and only while the list shows no scrollbar, so the list keeps `scrollbar-gutter: stable` from 130 columns |
| Textual 8.2.8 | A widget whose `render()` uses `self.size.width` and whose `get_content_height(container, viewport, width)` returns the matching height is right on every frame after a selection change or a resize; a `Static` rebuilt in `on_resize` showed one or two wrong frames. A class that sets `layout: vertical` on `.field-row` re-arranges it in the same frame, and a row with `display: none` takes no height. A class set from `MachinePanes.on_resize` read stale widths and could stay wrong; the app's `on_resize` has the new screen size |
| Textual 8.2.8 | Textual binds no Escape on `App` or `Screen`. A modal's `priority=True` bindings run before an app binding for the same key; `KeyTable` and the footer skip `show=False` bindings. `Content.truncate(n, ellipsis=True, pad=True)` is exactly n cells; widths are measured with `Content(text).cell_length`, never `len()` |
| Textual 8.2.8 | `ModalScreen` draws its backdrop as `$background 60%`, and a subclass's `DEFAULT_CSS` wins over it. A frame with `width: auto` needs `width: auto` on its `Static` children too, or they get no cells. `max-width` in cells does not clamp to the screen, so the modals' 72-cell cap applies only from 80 columns (`-large`). A border title needs the frame at least the title's width plus 6. A docked row adds nothing to the auto width, its margin is not painted (`padding-top: 1` gives the blank row above a hint row) and it needs `width: 100%`, or text scrolled under it shows beside it; `.frame > .hint` is needed to beat `.frame > Static` |
| Textual 8.2.8 | `Input`, `RadioSet`, `Checkbox`, `TextArea` and `Button` take `compact=True`: one row and `border: none !important`, so a focus border needs `!important`. `Input`'s default `width: 100%` beside a 12-cell label overflows the row, so its cell is `width: 1fr`; `width: 32` needs `max-width: 100%` at 40 columns. A class set from a focus event and a `:focus-within` rule both lag one frame; a rule on the widget's own `:focus` is right on the first frame. The placeholder and suggestion color is 3.5:1 on a `$panel` field and the selection text 3.99:1; `$text-muted` gives 7.06:1 and `$block-cursor-foreground` 4.96:1. `Button` binds only Enter, parses markup in a plain-string label and draws focus as bold reverse |
| Textual 8.2.8 | `RadioButton` and `Checkbox` draw their mark from `BUTTON_INNER`, which may be a property; Textual's `RadioButton` draws `●` in both states, the unselected one `#000011` (1.35:1). A rule `RadioSet > RadioButton > .toggle--button` in a screen's `DEFAULT_CSS` loses to Textual's own; an id selector such as `#key-system > RadioButton > .toggle--button` wins. Rings swapped into a mounted `RadioSet` break its exclusivity, so they are composed from the start |
| Textual 8.2.8 | In an `OptionList` a prompt with `"\n"` is a multi-line option, and a line Textual wraps restarts at column 0, so a wrapped key label's second line starts in the marker's column. Pre-wrapped lines are built for `size.width - 1` with `scrollbar-size-vertical: 1`, or the scrollbar's column rewraps them; `scrollbar-gutter: stable` adds a blank row. Inside an auto-width frame, an `OptionList` or `RadioSet` with `width: auto` takes its content's width, cuts a longer line off instead of wrapping it and ignores a scroll container's scrollbar column; `width: 1fr` fits both to the body, which `test_a_long_key_label_is_shown_whole` pins. Observed in a probe only, not pinned by a test: `max-width: 100%`, `width: 100%` and `width: initial` on that `OptionList` each crashed the layout with `ValueError: range() arg 3 must not be zero` |
| Textual 8.2.8 | A row shown or hidden in a handler is not yet in the layout there: `scroll_visible` called directly in `_validate` did not bring the focused field back into view at 40x16, and `call_after_refresh(node.scroll_visible, animate=False)` does, which `test_an_error_above_the_focused_field_keeps_it_in_view` pins. A `Static.update` that changes a widget's height reaches the layout later still: in the key picker a scroll scheduled with `call_after_refresh` from the highlight handler ran before the note's new height, so `KeySetup` watches `#key-body`'s `virtual_size` and scrolls the focused list into view from there (`test_the_highlighted_key_stays_in_view_on_a_small_terminal`). No CSS-only arrangement gave a frame as tall as its content, at most 90%, in which only the fields scroll (seven variants tried); `max-height` set from Python on the scrolling part does |
| Python 3.14.7 | `webbrowser.WindowsDefault` uses `os.startfile`; asyncio and subprocess sources were read for signal handling; `argparse` formats an epilog with `%` only when it contains `%(prog)` |
| Python 3.14.8 | The changelog and the CPython `v3.14.7..v3.14.8` diff change `asyncio` transports, `start_tls` hostname checks and call-graph records, and `str()` of `subprocess.CalledProcessError`; nothing in `webbrowser` or `argparse`. `asyncio/runners.py`, `signal`, `subprocess.run` and `Popen.wait`, `os.startfile`, `webbrowser` and `argparse` are unchanged, so the 3.14.7 notes still hold. A Windows console read that Ctrl+C cancels now starts over (gh-72353); Workbench reads no console input itself, and Textual reads it through `ReadConsoleInputW` |
| Python 3.14.10 | The 3.14.9 and 3.14.10 changelogs and the CPython `v3.14.8..v3.14.10` diff leave `subprocess`, `signal`, `asyncio/runners.py`, `asyncio/events.py`, `asyncio/windows_events.py`, `webbrowser`, `argparse`, `tomllib`, `socket.py`, `glob`, `urllib.parse`, `ipaddress`, `json`, `platform` and `importlib.metadata` unchanged, and change nothing in `os.startfile` or `os.replace`, so the 3.14.7 and 3.14.8 notes still hold. Changed near Workbench: `asyncio.shield` sends an exception in the shielded future to the loop's handler only if it is never retrieved (gh-156321; Textual 8.2.8 shields its shutdown and `push_screen_wait`); `asyncio.gather` and `as_completed` bookkeeping; the Windows proactor's pipe and datagram transports and the Unix child watchers, which neither Workbench nor Textual opens (Workbench imports no `asyncio` and starts children with `subprocess`); `tempfile.TemporaryDirectory` cleanup, not `mkstemp`; `shutil.rmtree`'s error callback, not `which` or `copymode`; `os.scandir` iterators shared between threads; a thread-safe `os.strerror`; the warnings lock across `fork`; `threading.Condition.wait`, which `Event.wait` uses, rejecting a NaN timeout (gh-160326); `io.TextIOWrapper` fixes for reentrant calls and races; and, on sockets that neither Workbench nor Textual opens through `asyncio`, a selector transport clearing its read callback when the connection is lost and `create_connection` and `start_tls` dropping their waiter after a failure. After this read, the terminal fixture and the app smoke check ran on 3.14.10 in Ghostty ([validation](validation.md#dependency-update-2026-11-22)) |
| OpenSSH 10.5p1 and Windows OpenSSH 9.5p2 | Run with `-F none -G`, which reads no configuration and connects nowhere, on the exact argument lists `ssh_arguments` builds. `Host` matching is case-sensitive. `ssh -F <fictional file> -G` printed `identityfile` with `~/` unexpanded and the default list when none is configured |
| Win32-OpenSSH (`w32-doexec.c`, `pwd.c`) | Windows sshd starts the default shell as `"c:\windows\system32\cmd.exe" /c "<command>"`; cmd.exe counts that whole line against 8191 characters (read, and measured locally with `cmd.exe /c`) |
| Linux | Browser dispatch is covered with substituted boundaries; on 2026-10-30 `gio open` opened one approved URL on an Arch Linux desktop ([validation](validation.md#linux-desktop-checks-2026-10-30)) |
