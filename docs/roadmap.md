# Roadmap

What is being built now, what comes next, and what is already done. This is
the only backlog: Obsidian notes may link here but keep no second list. How a
task moves from here to a release is in [the workflow guide](workflow.md).

## Now

No task is in progress.

## Next

Nothing is planned.

## Backlog

Deferred findings from reviews and manual checks, grouped by area. "From"
names the task, release or pull request where each was found; the context is
in [the archive](archive/roadmap-tasks-1-18.md) for Tasks 1-18 and in the pull
request for later ones. Each needs its own task before work starts. Rows
decided against are under [Will not fix](#will-not-fix), each with its reason.

### Interface

| Item | From |
| --- | --- |
| An empty schema 1 file is told to add `[[machines]]` entries, which that schema rejects; the hint should name `schema_version = 2` | 8 |
| Duplicate messages show internal locations such as `machine.links[1].name` | 9 |
| Changing a direct machine's ID makes SSH ask to trust its host key again; the form gives no hint | 9 |
| The details pane does not show key-login state | 12 |
| A theme in the terminal's 16 ANSI colors would let Workbench follow the terminal's palette; it needs a new flag or setting | 27 |
| Timer rounds turn every machine to checking every 30 seconds, so the header leaves `all online` and every row spins each round; keeping the last result until the new one arrives would calm the screen | 27 |
| In the details' label row a cut-off name's `…` sits directly against the ID, with no space, such as `Long identifier machin…fictional-long-identi…`; a one-cell gap has to fit the ID's half-row cap and the two label-row tests that pin the ID's width and the name's half | 29 |

### Key setup

| Item | From |
| --- | --- |
| A wrapped key label's second line starts in the marker's column, one cell left of the label | 30 |
| The key picker's focused target-system rings show the band and bold but no `▌` bar, unlike the form's connection row | 30 |
| The key picker does not scroll its focused list back into view after a resize that changes only the height, such as 40x16 to 40x14 (seen in a headless run) | 30 |

### Machine file and forms

| Item | From |
| --- | --- |
| Link names with surrounding spaces do not survive the edit form (since 0.4.2 a name with a line break no longer loads) | 9 |
| `Include` lines are missed when the SSH folder path contains `[` | 9 |
| The `links` box wraps a long line inside a word, such as in the middle of a URL, and its cursor line has no highlight | 30 |

### Exported aliases

| Item | From |
| --- | --- |
| An exported ID may equal another machine's alias, or a `Host` the user adds later; the form checks only the user's literal `Host` names at save | 13 |
| The Include check does not follow the user's own `Include` files, compares names case-sensitively, and counts an `Include` of a same-named file in another folder | 13 |

### Tests and tooling

| Item | From |
| --- | --- |
| `test_no_external_actions_rejects_every_shared_boundary` passes even without a direct `subprocess.run` guard, because the guarded `Popen` fails first; assert that every guarded attribute is the fixture's own function | 7 |
| No test proves that `check_links.install_fixture_guards` and `package_smoke.reject_external_actions` install the shared guards | 7 |
| The strings test in `tests/test_tooling.py` misses inline children such as `["python", "-I", "-c", "..."]`; also reject a `"-c"` string | 7 |
| `package_smoke.guarded_boundaries()` inserts `scripts/` at the front of `sys.path`; load the list by path or append it instead | 7 |
| The `%(prog)` branch of the `--help` epilog has no test | 8 |
| A few schema tests match message prefixes instead of exact strings | 8 |
| `test_actions_wait_for_the_rebuilt_list` collects the active bindings without asserting them | 9 |
| The failure paths of `write_exports` and `add_include` have few tests | 13 |
| `test_windows_install_script_has_no_comment_lines` checks only lines that start with `#`, so it misses PowerShell `<# #>` block comments and trailing `#` comments | 23 |
| Nothing keeps `PACKAGE_MODULES` in `scripts/package_smoke.py` complete: a new module left out of it and imported lazily would escape the loader check's `SyntaxWarning` test without notice | 26 |
| `UV_COMPILE_BYTECODE=1` in the environment makes the package check's `uv pip install` compile the wheel, which hides a `SyntaxWarning` from both stderr checks; the precompile test checks only the flag | 26 |
| `scripts/check_terminal.py` replaces only Connect: K reaches the real `ssh-keygen` and then SSH through the real SSH config, although the script's docstring says it never invokes SSH; a discarded manual run started ssh-keygen this way | 24 |
| setup-uv v10.4.0 adds a `require-checksums` input, which CI leaves at `false`; a proposal is to set it to `true`, so that a uv pin newer than the action's bundled checksums fails the job instead of installing without a checksum check (not tried) | [#53](https://github.com/jkosber/ssh-workbench/pull/53) |
| `test_ctrl_s_saves_what_the_keys_before_it_typed[ctrl+q after ctrl+s]` reads `app.is_running` once the form has closed, before the deferred Ctrl+Q quit has run. It failed once on the Windows runner and 3 of 1,200 runs on `main` with 16 workers; a test-only fix | [#64](https://github.com/jkosber/ssh-workbench/pull/64) |
| On Windows, `platform.node()` at the app's start runs `ver` through a shell when Python's WMI query fails, the standard library's fallback. The link fixture rejects that call: three `tests/test_link_fixture.py` cases failed once on the Windows runner and passed in the next two runs of the same commit. Reading the computer's name another way would keep the start free of a child process | [#67](https://github.com/jkosber/ssh-workbench/pull/67) |
| `test_result_line_recomputes_on_resize` reads the result line's height one pause after a resize. It failed once on the Windows runner; with every Textual timer 40 ms late it failed 160 of 200 times on `main` at `1e33300`, and never at 30 ms; a test-only fix | [#67](https://github.com/jkosber/ssh-workbench/pull/67) |

### Will not fix

Decided on 2026-12-09, when the backlog was sorted at the project's closeout.
A row goes back to its area above when its reason stops holding.

| Item | From | Why not |
| --- | --- | --- |
| The first creation of `ssh-workbench.config` isn't named in the result line | 13 | The Include question shown right after that save names the file and the line to add |
| When the local `TERM` is terminal-specific (`xterm-ghostty`, `xterm-kitty`), full-screen programs on a host without that terminfo entry may reject it, and Ghostty's shell integration does not apply because Workbench runs `ssh` directly (not observed); a proposal is to run `ssh` with `TERM=xterm-256color` in that case, which `SetEnv TERM=xterm-256color` in the user's SSH config already does | [#36](https://github.com/jkosber/ssh-workbench/pull/36) | Not observed; `SetEnv TERM=xterm-256color` in the user's SSH config covers a host that needs it, without Workbench changing what `ssh` receives |
| Keys Textual reads while C hands over the terminal (it keeps reading for up to 0.1 s) run as shortcuts when the child exits, however long it ran: a second C reconnects, Q quits, K opens key setup; seen only with synthetic typing (a `k` typed after `c` opened key setup when the child returned) | 24 | Seen only with synthetic typing, in the 0.1 seconds Textual keeps reading after C |
| Two-row list entries, a bold name over a muted second line, would show more per machine but fit fewer machines on screen | 27 | The 0.4.0 design keeps one row per machine so that more machines fit |
| Toast notifications could report connection and link results; the result line stays, because it survives a terminal handoff and toasts expire | 27 | The result line reports both and survives a terminal handoff; toasts expire |
| Under 60 columns the first frame after startup or a resize shows the panes side by side for about 100 ms before they stack: Textual 8.2.8 keeps a container's arrangement cache across its own `layout` change, and clearing it needs a private method | 28 | Clearing the cache needs a private Textual method, which the project does not use; the frame lasts about 100 ms |
| Behind a form or question the main screen stays readable as faint text, while the app smoke check in the testing guide expects no readable text there; one of the two should change | 0.4.0 | The testing guide now expects a darkened screen, which is what shows, so the two no longer disagree |
| After a rebuild, `app.py` scrolls the list to its highlighted row with `call_after_refresh`, the pattern that let the form's scroll run on the layout from before an error row appeared; whether the screen can run that scroll before the rebuilt list is laid out was not probed | [#58](https://github.com/jkosber/ssh-workbench/pull/58) | Not observed in any run; the form's case of this pattern was fixed where it showed, in pull request 58 |
| The login test also accepts keys from a `Host` entry in the user's SSH config that matches a direct machine's address (documented); the only fix, `-F none`, would drop the user's config for that address | 14 | Documented, and the only fix would drop the user's SSH config for that address |
| The key picker's frame stays at its width cap (72 cells from 80 columns, 90% below) even for one short key; hugging the content would make the frame change width as notes come and go, and needs a minimum width for the docked hint row | 30 | A frame that hugged its content would change width as notes come and go |
| URLs containing U+202E or U+200B pass validation; the display already escapes them | 0.1.0 review | The display escapes them, so the screen shows what the file holds |
| `Host` names are read on the UI thread when a form opens; a slow network share would pause the screen | 9 | Not observed; it needs an SSH folder on a slow share, and reading in the background would fill the form's suggestions late |
| Every `\` in a key path becomes `/`, also on Linux, where `\` is a legal file-name character | 13 | A backslash in a Linux key file's name is rare, and the conversion is what lets a Windows path work in an SSH config |
| The generated file is not rewritten at startup or after an outside reload; a hand-set `export_alias` waits for the next save | 13 | Workbench writes files only on a save; a rewrite at startup would write without the user acting |
| `exports.py` copies `store.py`'s error wording, and its extra `chmod 600` calls repeat what the atomic write does | 13 | Harmless repetition; the parser copy, the part that could drift, went in pull request 67 |
| The 60x20 many-links picker test does not press Escape; the 80x24 test covers Escape restoring selection and focus | 8 | The 80x24 test covers Escape restoring selection and focus |
| The stub in `test_pending_request_is_bounded_and_preserves_new_selection_and_scroll` waits at most 10 s to be released. With 16 pytest-xdist workers on 16 logical CPUs the test took 14.5 s, against 5.3 s alone, and failed in four full runs of four; with four workers, the count CI uses, it passed in every run | [#63](https://github.com/jkosber/ssh-workbench/pull/63) | The gate and CI run four workers, where it passed in every run |
| `support.wait_for` gives a condition 5 s. `test_reload_selects_the_same_machine_not_the_same_row` ran out of it in one of two full runs with 32 workers on 16 logical CPUs, and in no run with 16 or four | [#63](https://github.com/jkosber/ssh-workbench/pull/63) | It ran out only with 32 workers; the gate and CI run four |
| `test_long_values_wrap_scroll_and_reset` presses End and then calls `wait_for_scheduled_animations`, the pattern that let `test_return_preserves_scroll_and_literal_details` read the scroll before it started. It passed 60 of 60 times with 30 ms late timers, so it was left as it is | [#63](https://github.com/jkosber/ssh-workbench/pull/63) | It passed 60 of 60 times with 30 ms late timers; if it fails, it gets the wait its sibling test got |

## Done

Each finished task, the pull request that merged it and the release that
shipped it. The full acceptance criteria of Tasks 1-18 are in
[the archive](archive/roadmap-tasks-1-18.md), with their evidence in
[the archived log](archive/validation-tasks-1-18.md); later tasks keep theirs
in the pull request description.

| Task | Delivered | PR | Release |
| --- | --- | --- | --- |
| Bootstrap | Packaging, startup, help and version, tests, CI | - | - |
| 1 | Load and validate the project file | [#1](https://github.com/jkosber/ssh-workbench/pull/1) | 0.1.0 |
| 2 | Browse projects and their details | [#2](https://github.com/jkosber/ssh-workbench/pull/2) | 0.1.0 |
| 3 | Launch native SSH and return cleanly | [#3](https://github.com/jkosber/ssh-workbench/pull/3) | 0.1.0 |
| 4 | Error messages and opening links | [#4](https://github.com/jkosber/ssh-workbench/pull/4) | 0.1.0 |
| 5 | Usability checks and the 0.1.0 review | [#5](https://github.com/jkosber/ssh-workbench/pull/5) | 0.1.0 |
| 6 | Default machine file, user README, MIT license, release | [#6](https://github.com/jkosber/ssh-workbench/pull/6) | 0.1.0 |
| - | Record the 0.1.0 release | [#7](https://github.com/jkosber/ssh-workbench/pull/7) | 0.2.0 |
| 7 | Tooling cleanup | [#8](https://github.com/jkosber/ssh-workbench/pull/8) | 0.2.0 |
| 8 | Machines replace projects | [#9](https://github.com/jkosber/ssh-workbench/pull/9) | 0.2.0 |
| 9 | Add, edit and delete machines | [#10](https://github.com/jkosber/ssh-workbench/pull/10) | 0.2.0 |
| 10 | Live status | [#11](https://github.com/jkosber/ssh-workbench/pull/11), [#12](https://github.com/jkosber/ssh-workbench/pull/12) | 0.2.0 |
| 11 | Alias rename detection | [#13](https://github.com/jkosber/ssh-workbench/pull/13) | 0.2.0 |
| 12 | Key login setup | [#14](https://github.com/jkosber/ssh-workbench/pull/14) | 0.2.0 |
| 13 | Exported aliases | [#15](https://github.com/jkosber/ssh-workbench/pull/15) | 0.2.0 |
| 14 | Release 0.2.0, with real-target checks | [#16](https://github.com/jkosber/ssh-workbench/pull/16) | 0.2.0 |
| - | Record the 0.2.0 release and follow-up checks | [#17](https://github.com/jkosber/ssh-workbench/pull/17) | 0.2.1 |
| - | UI tests wait for pushed screens to mount | [#18](https://github.com/jkosber/ssh-workbench/pull/18) | 0.2.1 |
| 15 | Key setup fixes from real use | [#19](https://github.com/jkosber/ssh-workbench/pull/19) | 0.2.1 |
| 16 | Release 0.2.1 | [#20](https://github.com/jkosber/ssh-workbench/pull/20) | 0.2.1 |
| - | uv 0.13.4 security pin | [#21](https://github.com/jkosber/ssh-workbench/pull/21) | 0.2.2 |
| 17 | Ctrl+C, large-key and status fixes; Python 3.14.8 | [#22](https://github.com/jkosber/ssh-workbench/pull/22) | 0.2.2 |
| 18 | Release 0.2.2 | [#23](https://github.com/jkosber/ssh-workbench/pull/23) | 0.2.2 |
| 19 | Documentation and workflow guides; Tasks 1-18 archived | [#24](https://github.com/jkosber/ssh-workbench/pull/24) | 0.3.0 |
| 20 | UI makeover: theme, status header, responsive layout | [#25](https://github.com/jkosber/ssh-workbench/pull/25) | 0.3.0 |
| - | Release 0.3.0 | [#26](https://github.com/jkosber/ssh-workbench/pull/26) | 0.3.0 |
| 21 | Status and alias fixes; K's late answer | [#27](https://github.com/jkosber/ssh-workbench/pull/27) | 0.3.1 |
| - | Release 0.3.1 | [#28](https://github.com/jkosber/ssh-workbench/pull/28) | 0.3.1 |
| 22 | Key setup fixes: no empty key list, keys without a `.pub` named, Ctrl+C naming its step, plain-text Windows errors, a login shell check | [#29](https://github.com/jkosber/ssh-workbench/pull/29) | 0.3.2 |
| - | Release 0.3.2 | [#30](https://github.com/jkosber/ssh-workbench/pull/30) | 0.3.2 |
| 23 | Key setup follow-ups: a configured `.pub` names its key, the picker at 60x20, the Windows script's result order and one-line errors | [#31](https://github.com/jkosber/ssh-workbench/pull/31) | 0.3.3 |
| - | Release 0.3.3 | [#32](https://github.com/jkosber/ssh-workbench/pull/32) | 0.3.3 |
| - | CI runs once for a push to a pull request | [#33](https://github.com/jkosber/ssh-workbench/pull/33) | 0.3.4 |
| - | The repository is public; docs no longer call it private | [#34](https://github.com/jkosber/ssh-workbench/pull/34) | 0.3.4 |
| - | The package check precompiles its dependencies before its timed steps | [#35](https://github.com/jkosber/ssh-workbench/pull/35) | 0.3.4 |
| - | Manual checks cover Ghostty on Linux; the terminal fixture runs on Linux | [#36](https://github.com/jkosber/ssh-workbench/pull/36) | 0.3.4 |
| - | The validation log records the terminal fixture in Windows Terminal | [#37](https://github.com/jkosber/ssh-workbench/pull/37) | 0.3.4 |
| - | Eight deferred findings join the backlog; the validation log records uppercase letters in Ghostty | [#38](https://github.com/jkosber/ssh-workbench/pull/38) | 0.3.4 |
| 24 | Letter keys work with Caps Lock on or typed as capitals | [#39](https://github.com/jkosber/ssh-workbench/pull/39) | 0.3.4 |
| 25 | Details reset before the next frame, so the scroll test's check after Down no longer depends on a refresh | [#40](https://github.com/jkosber/ssh-workbench/pull/40) | 0.3.4 |
| - | Release 0.3.4 | [#41](https://github.com/jkosber/ssh-workbench/pull/41) | 0.3.4 |
| - | The validation log records Caps Lock in Windows Terminal | [#42](https://github.com/jkosber/ssh-workbench/pull/42) | 0.4.0 |
| 26 | Tooling hygiene: the package check reads the loader child's stderr, four test and doc fixes from the backlog, and the Windows check policy | [#43](https://github.com/jkosber/ssh-workbench/pull/43) | 0.4.0 |
| 27 | Colors, glyphs and states: one color table, muted offline, lowercase state words, a block spinner, the attention-ordered header | [#45](https://github.com/jkosber/ssh-workbench/pull/45) | 0.4.0 |
| - | 20 audit findings fixed in key setup, SSH config reading, exports and the package check | [#46](https://github.com/jkosber/ssh-workbench/pull/46) | 0.4.0 |
| - | AGENTS.md keeps only the repository-specific rules and adds the plan-location and test-guard rules | [#47](https://github.com/jkosber/ssh-workbench/pull/47) | 0.4.0 |
| - | AGENTS.md opens with its Extends line and links CONTRIBUTING.md for setup, commands and dependencies | [#48](https://github.com/jkosber/ssh-workbench/pull/48) | 0.4.0 |
| - | App icon: full, launcher and contained SVGs, a launcher PNG and a Windows `.ico`; the README shows it | [#49](https://github.com/jkosber/ssh-workbench/pull/49) | 0.4.0 |
| - | The circuit S sits at the center of the tile in every icon version | [#50](https://github.com/jkosber/ssh-workbench/pull/50) | 0.4.0 |
| 28 | Layout and breakpoints: label rows and dividers instead of borders, a clamped list width, one result line with glyphs, a width-driven footer with `?` and the key panel, breakpoints at 60/100/130 columns and 24 rows, lowercase empty states, the headless capture script | [#51](https://github.com/jkosber/ssh-workbench/pull/51) | 0.4.0 |
| 29 | List rows and details: a selection marker and readable bands, row targets from 100 columns that follow the last check, a column header and user column from 130, five details rows with unset rows left out, a links block whose URLs wrap in their own column, labels above values in a narrow details pane, Escape on the key panel, shared test helpers | [#52](https://github.com/jkosber/ssh-workbench/pull/52) | 0.4.0 |
| - | Dependency update: pytest 9.2.0, pytest-asyncio 1.5.0 and Ruff 0.17.6; uv 0.13.9 and setup-uv v10.4.0 in CI; Python 3.14.10 for its security fixes; the other locked packages refreshed | [#53](https://github.com/jkosber/ssh-workbench/pull/53) | 0.4.0 |
| 30 | Forms and pickers: a near-solid backdrop, frames sized to their content, a hint row in the footer's style on every modal, one-row form fields with labels beside them, error rows on demand, named buttons, radio and checkbox marks that differ by shape, a selection marker in both pickers, two-line link options, key picker spacing | [#54](https://github.com/jkosber/ssh-workbench/pull/54) | 0.4.0 |
| - | The README image retaken in Windows Terminal with the new look; the validation log records the overhaul's look check there | [#55](https://github.com/jkosber/ssh-workbench/pull/55) | 0.4.0 |
| 31 | A direct machine's `connect` value breaks before its port instead of at the row's edge, so a port is never split across two rows | [#57](https://github.com/jkosber/ssh-workbench/pull/57) | 0.4.0 |
| - | Release 0.4.0 | [#56](https://github.com/jkosber/ssh-workbench/pull/56) | 0.4.0 |
| - | The form scrolls to the focused field again once an error row is laid out; look tests wait until the footer has its keys | [#58](https://github.com/jkosber/ssh-workbench/pull/58) | 0.4.1 |
| - | CI's checks job gets 20 minutes; the Windows job ran 7.5 to 9.6 minutes against 10 and was cancelled once at the limit | [#59](https://github.com/jkosber/ssh-workbench/pull/59) | 0.4.1 |
| - | Release 0.4.1 | [#60](https://github.com/jkosber/ssh-workbench/pull/60) | 0.4.1 |
| - | Agent instructions audited: every rule a test can check is a test (`tests/test_tooling_*.py`, `scripts/check_commits.py` and a CI job for the commit rules), `AGENTS.md` is a short root file with a routing table, each past fix has a property test and each module its invariants, and the sixteen bugs these found are fixed | [#61](https://github.com/jkosber/ssh-workbench/pull/61) | 0.4.2 |
| - | Release 0.4.2 | [#62](https://github.com/jkosber/ssh-workbench/pull/62) | 0.4.2 |
| - | The gate runs the suite with four pytest-xdist workers: the Windows `checks` job took 342 s, 304 s of it pytest, against 889 s before. `asyncio_default_fixture_loop_scope` is set, which ends pytest-asyncio's warning, and two tests wait for the layout and for End's scroll instead of reading the screen too early | [#63](https://github.com/jkosber/ssh-workbench/pull/63) | 0.4.3 |
| - | Saves, `ssh -G` and alias state: a failed save keeps the previous backup, and a save whose backup cannot be replaced stands with a note on the result line; a save through a symbolic link writes its target and keeps the link; a hanging `Match exec` command ends with `ssh -G`'s timeout, through its process group on POSIX and a Job object on Windows; a save during R keeps an alias listed again checking; after a failed startup review a kept alias reaches the state file, and an unchanged state is not written | [#64](https://github.com/jkosber/ssh-workbench/pull/64) | 0.4.3 |
| - | Form and key picker keys: the connection row highlights its filled ring, Tab after Cancel reaches the first field, Space presses the form's buttons, keys scroll a question that does not fit, and in K's picker Up and Down choose the target system, also when keys arrive together | [#65](https://github.com/jkosber/ssh-workbench/pull/65) | 0.4.3 |
| - | Release 0.4.3 | [#66](https://github.com/jkosber/ssh-workbench/pull/66) | 0.4.3 |
| - | `app.py` split into modules, behavior unchanged: the theme and the stylesheet in `theme.py`, the list, footer, result-line and key-panel widgets in `widgets.py`, URL and target wrapping and the details' widgets in `details.py`, key setup's wording helpers in `keysetup.py`, the link picker in `forms.py`; `exports.py` reads SSH config lines with `sshconfig.py`'s parser instead of a copy | [#67](https://github.com/jkosber/ssh-workbench/pull/67) | Unreleased |
| - | Backlog sorted at the project's closeout: 19 rows are under Will not fix, each with its reason, 31 stay deferred, two of them new from pull request 67's CI runs, and one row is reworded | [#68](https://github.com/jkosber/ssh-workbench/pull/68) | Unreleased |
| - | `AGENTS.md` names the native checks by pointing to the testing guide: the pattern it gave also matched `check_package.py` and `check_commits.py`, which the CI jobs run | [#69](https://github.com/jkosber/ssh-workbench/pull/69) | Unreleased |

## Deferred ideas

Outside the current scope; each would need its own task: tmux integration,
automatic discovery, file transfer, cloud sync, embedded terminals, AI
features, Proxmox controls and a plugin framework.
