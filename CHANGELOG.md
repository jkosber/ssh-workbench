# Changelog

Changes by release, newest first. Version numbers follow the policy in
[the workflow guide](docs/workflow.md#versions).

## Unreleased

## 0.4.3 - 2026-12-09

Eleven fixes. Six are for keys in the form, in the delete and `Include`
questions and in K's key picker; five are for saves and their backup, a
machine file that is a symbolic link, `ssh -G` and the state file.

None of them refuses a machine file that 0.4.2 loaded. Two change behavior
that someone may rely on: in K's key picker, Up and Down in the target system
list now choose the system, and a save through a symbolic link writes the
linked file instead of replacing the link. Such a save now fails where 0.4.2
replaced the link with a regular file: when the link is a loop, points into a
folder that does not exist, or points to a file in a folder Workbench cannot
write.

### Fixed

- Editing a direct machine, Space on the form's connection row keeps Direct
  (addresses). Before, the row's highlight started on SSH alias, so Space
  switched the machine to an alias.
- In the form, Tab after `esc cancel` goes to the `id` field. Before, it
  first stopped on the scrolling area of the fields, where nothing showed the
  focus.
- Space presses the form's `^s save` and `esc cancel` buttons, as Enter
  does. Before, Space did nothing there.
- Up, Down, Page Up, Page Down, Home and End scroll the delete and the
  `Include` question when their text does not fit a small terminal. Before,
  nothing in them could be scrolled from the keyboard.
- In K's key picker, Up and Down in the target system list choose the system
  they move to, so Tab, Down, Enter starts with Windows, as the `tab system`
  hint suggests. Before, Down only moved the highlight and Enter then started
  with POSIX.
- In K's key picker, Down, Space, Up and Space in the target system list end
  on the system those keys reached. Before, when the keys arrived together,
  the list could end on Windows after they had reached POSIX, and Enter then
  started with Windows.
- A save keeps the previous `machines.toml.bak` until the new file is in
  place. Before, the backup was replaced first, so a save that then failed had
  already lost it. When only the backup cannot be replaced, for example
  because a folder has its name, the save stands and the result line ends with
  "The backup machines.toml.bak could not be replaced; it holds an older
  copy." Before, such a backup stopped every save.
- Saving a machine file that is a symbolic link writes the file the link
  points to and keeps the link; the backup and the state file stay next to the
  link. Before, the save replaced the link with a regular file and the linked
  file kept its old text.
- When `ssh -G` gives up on an alias after 10 seconds, the commands its
  `Match exec` lines started end with it, on Windows too. Before, a command
  that hung kept running, and one more could pile up at each startup, **R** or
  **K**.
- A save during **R** leaves an alias that **R** finds listed again checking
  until its answer comes. Before, it showed alias not found until then.
- After a startup review that could not read the SSH config, saving a machine
  that keeps a missing alias updates the state file, so the next **R** does not
  mark the alias missing again; after such a startup, a state that did not
  change is not written. Before, the save never reached the state file.

## 0.4.2 - 2026-12-08

Sixteen fixes. Most are for key paths and SSH config lines that Workbench
read differently from OpenSSH or from the system, for K, for keys typed right
before Enter or Ctrl+S, and for Q right after Y or Ctrl+S.

Four of them refuse a machine file that loaded before: one with a key path
that ends in `..` or starts with `-`, a `~/` key with a part that starts like
a Windows drive, or a link name with a line break.

### Fixed

- A key path that ends in `..`, such as `/..` or `C:\..`, no longer loads: it
  names a folder, like the roots that were already refused.
- A key path that starts with `-` no longer loads. Before, `-:/name` did,
  because Windows path rules read `-:` as a drive.
- A `~/` key with a part that starts like a Windows drive, such as
  `~/.ssh/D:name`, no longer loads. Before, Windows expanded it to `D:name`,
  outside the home folder.
- Workbench ends an SSH config line only at a line feed, as OpenSSH does.
  Before, a carriage return, a form feed or a Unicode line separator inside a
  line also ended it, so an `Include` after one was followed although OpenSSH
  never reads that file.
- The check for Workbench's `Include` line reads lines the same way. Before,
  a commented-out `Include` after one of those characters counted as present,
  and the line was never offered.
- K on a POSIX target starts the key on a new line when `authorized_keys`
  ends in a NUL byte. Before, the key was appended to that line.
- Words in an SSH config line end only at a space or a tab, as in OpenSSH.
  Before, a form feed, a carriage return inside the line or a Unicode space
  also split them, so part of an `Include` path could be read as a file of its
  own.
- In the link list, Enter opens the link that Up or Down typed just before it
  reached. Before, when the keys arrived together, Enter opened the link
  highlighted before the move.
- K no longer offers to create a key when a dangling symbolic link already
  has the new key's name or its `.pub` name. Before, Create was offered and
  `ssh-keygen` was pointed at the link.
- Two saves in a row no longer end Workbench with an error or show another
  machine's details. Before, the list the first save had replaced could still
  report a highlighted row once the second save was done.
- A machine-list highlight that reaches Workbench after its screens are
  closed, as it quits, is ignored. Before, it ended Workbench with a
  traceback.
- In K's key picker, Enter starts with the key and the target system that the
  keys typed just before it reached. Before, when the keys arrived together,
  Enter started with the key and the system chosen before them.
- In the machine form, Ctrl+S saves what was typed just before it. Before,
  when the keys arrived together, the save read the fields as they were
  before those keys.
- A link name with a line break, such as a carriage return or a Unicode line
  separator, no longer loads. Before, it loaded, but the form, which holds
  one link per line, could not save the machine back unchanged.
- Q right after Y in the delete question or right after Ctrl+S in the
  machine form quits Workbench once the machine file is written, and so does
  Ctrl+Q right after Y. Before, when the keys arrived together, the quit was
  lost. A key typed right after Ctrl+S also went into the focused field
  before the save, so the save wrote its character as part of that field, or
  failed.
- K lists a public key only under a name that ends in lower-case `.pub`.
  Before, on Windows, a file such as `id_a.PUB` was offered too, and choosing
  it failed, because Workbench took the same file for its private key.

## 0.4.1 - 2026-11-24

One fix, for the form on a small terminal.

### Fixed

- On a small terminal, the form keeps the field being typed in visible when
  an error row appears above it. Before, when the error row was drawn after
  the form had scrolled, the field could end one row below the form's
  fields.

## 0.4.0 - 2026-11-23

A new look for the whole app: panes under label rows instead of borders, one
result line, a footer that follows the width, a `?` key panel, and denser
rows, details, forms and pickers. Most of the fifteen fixes are for crashes
and unsafe paths in machine files, SSH config reading, exports, key setup and
opening links. Development moves to Python 3.14.10 and uv 0.13.9 for their
security fixes.

### Added

- An app icon in `docs/images/icon/`: the full icon (`ssh-workbench.svg`),
  a bolder version for desktop launchers (`ssh-workbench-launcher.svg` and
  `ssh-workbench-launcher-256.png`), a version whose screwdriver stays inside
  the tile (`ssh-workbench-contained.svg`) and a Windows icon built from it
  (`ssh-workbench.ico`). In every version the circuit S sits at the center
  of the tile. The README shows the icon.
- `scripts/capture_look.py` draws the main screen at eleven terminal sizes,
  from fictional machines, as SVG files in the ignored `.local/captures/look/`,
  to look at the layout without opening a terminal.

### Changed

- The panes have no borders. A label row tops each one: `machines` and the
  selected machine's position, such as `2/10`, over the list, and the
  machine's name and ID over the details. A thick cyan line under the label
  row marks the focused pane, and a dim line separates the panes. The list
  takes two fifths of the width, from 24 to 56 columns (up to 80 from 130
  columns), and scrollbars are one column wide.
- One result line replaces the help line and the two status lines. It stays
  blank until something happens, then shows the last connection result and
  the last link result, newest first, each after a symbol: `●` success,
  `×` failure, `›` a browser request accepted, `·` anything else. It takes up
  to three rows, two under 24 rows, and ends a longer result with `…`.
- Footer labels are lowercase, such as `c connect` and `r check`, with two
  spaces between keys. The footer takes one row from 80 columns, two from 45
  and three below that, so every key stays on screen.
- `?` shows a panel at the right of the panes with the keys for moving around,
  then Workbench's own; `?` again or Escape hides it.
- Rows show where each machine connects from 100 columns instead of 110: the
  alias, or the address that answered the last check, else the first. From
  130 columns a header row names the list's columns, `name`, `target` and
  `user`, and a direct machine's user shows in its own column. The list still
  moves above the details under 60 columns, now with the details' label row
  between them, and the result line's two-row limit starts under 24 rows
  instead of 20.
- The selected row has a cyan `▌` in its first column and a band that is
  brighter while the list has the focus; only the selected name is bold. The
  red of a missing alias and of failures is a little lighter, so it stays
  readable on the band.
- The details show up to five rows with lowercase labels: `status`,
  `connect`, `key`, `addresses` and `links`. `connect` says how C
  connects, such as `direct · admin@192.0.2.20:2222` or
  `alias · garden-host`, and takes the place of the connection, user and port
  rows. A direct target too wide for the details breaks before its port, such
  as `admin@studio-box.example.com` over `:2222`, so a port is never split
  across two rows. A row with nothing to show is left out instead of reading `Not set`
  or `From your SSH config`, and the ID and name rows are gone: the label row
  above shows both. A long ID there ends with `…`.
- Links show as a name column and a URL column, and a long URL wraps inside its
  own column, before a `/`, `?`, `&` or `#` where it can, else before a `.` or
  `-`. When the details are narrower than 48 columns, each label sits above
  its value and each URL below its link's name.
- The empty screens are muted lines instead of a box, such as
  `no machines in this file yet · a to add` with the file's path below, and
  they scroll when a long path doesn't fit.
- The header counts machines by status, worst first, such as
  `5 machines · × 1 alias not found · ○ 1 offline · ● 3 online`, and says
  `all online` when every machine is online. When the line doesn't fit, the
  least urgent states drop first, then the counts shrink to symbols.
- Offline machines show a grey ring instead of a red one; only a missing alias
  is red. Checking machines are blue, so they no longer look like can't check.
  Muted text, such as labels, is a little brighter.
- Checking machines show a turning block glyph that common terminal fonts
  have, and online dots no longer pulse.
- Status words in the details are lowercase now, as in the header, and any
  detail follows, muted, after a dot: `● online · 192.0.2.20`.
- The form's empty `addresses` field says which address is used,
  `online one is used, else the first`: the one the latest status check found
  online, else the first. It said the first one was used.
- Forms, questions and pickers darken the screen behind them almost to the
  background color and name their keys on their last row in the footer's
  colors, such as `y delete  n keep` and `enter open  esc cancel`, instead of
  a sentence. The questions and the link list are only as wide as their text,
  and the form only as tall as its fields.
- The form is denser: one row per field, with a lowercase label beside it
  (`id`, `name`, `connection`, `alias`, `addresses`, `user`, `port`, `key`,
  `export`, `links`), or above it under 60 columns. The explanations that
  were part of the labels show inside empty fields, an error takes a row only
  while there is one, and the buttons read `^s save` and `esc cancel`. The
  field you are in has a cyan bar at its left.
- Radio buttons show `●` when chosen and `○` when not, and the export
  checkbox `X` or `·`, so the choice no longer depends on color; the chosen
  mark is no longer green, which means online.
- The key picker has a blank row above "Key" and above "Target system" and a
  cyan `▌` on the highlighted key. On a small terminal its contents scroll and
  the row of keys stays at the bottom.
- The link list shows each link's name over its URL, which wraps under the
  name when it is long, with a cyan `▌` on the highlighted link.

### Security

- CI uses uv 0.13.9, and builds require `uv_build` 0.13.9 or later. Since
  0.13.5, uv rejects certificate chains that contain the compromised eMudhra
  intermediate keys
  ([release notes](https://github.com/astral-sh/uv/releases/tag/0.13.5)).
- Development and CI use Python 3.14.10. Since 3.14.8 it fixes security
  issues in `ssl`, which now rejects the same eMudhra keys, `tarfile`,
  `tempfile`, `http.cookiejar` and `mimetypes`, and updates the bundled pip
  and libexpat
  ([3.14.9](https://www.python.org/downloads/release/python-3149/),
  [3.14.10](https://www.python.org/downloads/release/python-31410/)).

### Fixed

- A machine file nested too deeply, or with an integer too long to read, now
  shows `TOML: could not parse the file`. Before, Workbench crashed, and when
  the file had changed outside Workbench the crash could print its path and
  text.
- K now says `This machine's key is a path for another system; nothing was
  installed.` when a machine's key is the other system's absolute form, such
  as `C:\Users\...` on Linux. Before, Workbench resolved that path against its
  working folder, so a key found there could be installed and tested.
- K pressed while the startup or R check of aliases still runs no longer sets
  up a key through an alias that check finds missing: the key picker doesn't
  open, or closes if it is already open. Before, Enter installed and tested
  the key through the old name, wherever SSH now sent it.
- O on Linux now runs `gio` only from an absolute PATH folder, and says the
  browser is unavailable when none has it. Before, a `.` or empty PATH entry
  let O run a `gio` from Workbench's working folder.
- An `Include` whose file is a link to a key, `known_hosts` or
  `authorized_keys` file, such as `hosts.conf` linked to `id_ed25519`, is no
  longer read. Before, Workbench opened that file and listed any `Host` names
  in it.
- A machine key that names only a root, such as `/`, `C:\`,
  `\\server\share\` or `//server/share`, is now a key error in the machine
  file and the edit form. Before, it loaded, and K on that machine crashed
  Workbench.
- K no longer offers a `.pub` file whose name before `.pub` is empty or only
  dots, such as `.pub` or `..pub`, and offers the SSH folder's other keys.
  Before, a `.pub` or `..pub` file holding a valid key made K crash Workbench
  on an alias machine or a machine without a key.
- A NUL byte in an SSH config line now ends that line, as it does for SSH, so
  `Host alpha<NUL>beta` lists `alpha`. Before, an `Include` with a NUL before
  a wildcard, such as `a<NUL>b/*`, made A and E crash Workbench, and the
  startup and R checks no longer said `alias not found` for an alias gone
  from the config.
- A save while a machine is exported, from a machine file whose folder name
  has a byte that isn't UTF-8, now shows `Can't export: the machine file's
  path can't be written to an SSH config.` Before, Workbench crashed after
  saving the machine file and never wrote `ssh-workbench.config`.
- K now finishes its steps and takes the terminal back when writing to stdout
  fails while the terminal is handed over, such as to a closed pipe or a full
  disk; the `SSH Workbench:` line that failed is not shown. Before, Workbench
  crashed, even after creating a new key.
- After a save or reload rebuilds a list longer than its pane, the selected
  machine's row stays on screen. Before, the list scrolled back to the top,
  so the row C and K act on could be hidden below it.
- An alias whose SSH host name has an empty label or a label of 64 or more
  characters, such as `lab..example.test`, now shows `offline`. Before, every
  check said `can't check: the check failed`.
- A save while a machine is exported, from a machine file whose folder name
  holds U+2028, U+2029 or U+0085, now rewrites `ssh-workbench.config`. Before,
  every save after the first refused with `ssh-workbench.config holds the
  exports of ...`, naming the path cut short at that character.
- A machine key starting with `~/` or `~\` that has a `..` or `.` part, or an
  empty part from a doubled or trailing separator, such as `~/../../etc/x`,
  is now a key error in the machine file and the edit form. Before, it loaded,
  C passed SSH a key outside the home folder, and an exported machine wrote
  that path to `ssh-workbench.config` as given.
- For an alias whose SSH config already names the key K would create, such as
  `IdentityFile ~/.ssh/id_ed25519_<id>`, Create no longer says the config
  doesn't name it, and a passing login test says `Key login works.` instead of
  saying SSH may have used another key. When `ssh -G` can't answer for the
  alias, each key says the config couldn't be read, and so does the login
  test's result; a passing test still says SSH may have used another key.
  Before, both cases told you to add an `IdentityFile` line.

## 0.3.4 - 2026-10-31

Letter keys work with Caps Lock on or typed as capitals, and a newly selected
machine shows its details from the top in its first frame. The repository is
public, and the manual checks run in Ghostty on Linux as well as in Windows
Terminal.

### Changed

- The GitHub repository is public, so installing from it needs no GitHub
  account or invitation.
- Opening links is tested on a real Linux desktop. The manual checks cover
  Ghostty on Linux as well as Windows Terminal, and `scripts/check_terminal.py`
  runs on Linux.

### Fixed

- Letter keys work with Caps Lock on or typed as capitals: each does what its
  lowercase key does, Y and N in the delete and Include questions included.
  The footer still shows them in lowercase.
- Selecting another machine shows its details from the top at once. Before,
  the first frame could show them scrolled down, as the previous machine was.

## 0.3.3 - 2026-10-24

Key setup follow-ups: a config that names a key by its `.pub` counts as
naming that key, the key picker uses the whole height so a note and a "Not
listed" line fit at 60x20, and an administrator's Windows install reports
its result only after setting the key file's permissions, with errors on one
line. Tagged privately.

### Fixed

- A config that names the public key (`IdentityFile ~/.ssh/x.pub`, as some
  SSH agents' guides suggest) counts as naming key x: K lists it as the key
  the config offers, without a "doesn't name this key" note. SSH uses such
  a line only through an agent that holds the key, so a failed login test
  says so and gives the `IdentityFile` line for the key itself.
- The key picker uses the whole terminal height before it scrolls, so at
  60x20 a note and a "Not listed" line fit.
- On a Windows target, an administrator's install says the key is installed
  only once the key file's permissions are set; if that step fails, only the
  error shows. An error message with line breaks prints on one line.

## 0.3.2 - 2026-10-24

Key setup fixes: K no longer opens an empty key list and names keys it can't
offer, Ctrl+C says which step it stopped, and a Windows install error prints
as plain text. Tagged privately.

### Fixed

- K no longer opens an empty key list: with no key to offer it says so. A
  machine's own key whose `.pub` file is missing or not valid is reported when
  K is pressed, before anything is handed over.
- For an alias, keys its SSH config offers that have no valid `.pub` file are
  named under the key list as "Not listed", instead of being left out
  silently.
- Ctrl+C during key setup says which step it stopped: while creating the key,
  before the install or during the install.
- An error in the Windows install script now prints as plain text, "SSH
  Workbench: the install stopped with an error: ...", instead of a block of
  CLIXML.

### Development

- `scripts/check_shells.py` checks that the POSIX install command works the
  same from bash, dash, zsh, fish and tcsh.

## 0.3.1 - 2026-10-23

Status and alias fixes: saves keep the alias checks in progress, `Match exec`
commands stay off the screen, and K's key list no longer opens after you
connect, open a form or select another machine. Tagged privately.

### Fixed

- Saving a machine while Workbench was still checking aliases at startup or
  after R no longer throws those checks away: alias machines show their
  status, Alias not found where it applies, and the state file is written,
  without pressing R again. Keeping a missing alias with a save during R
  also sticks.
- A `Match exec` command in the SSH config can no longer draw over
  Workbench's screen: `ssh -G` runs without the terminal.
- When reading the SSH config fails, aliases that were already missing at the
  last run stay Alias not found and are not checked.
- No state file is written next to a machine file deleted while Workbench
  runs.
- K's key list opens only if nothing happened since K: connecting, opening a
  form or selecting another machine first cancels it, and K again while it
  waits says it is still looking up the alias.

## 0.3.0 - 2026-10-23

A new look, a status header and a layout that follows the terminal's size,
with rewritten documentation. Tagged privately.

### Changed

- A new look: Workbench's own color theme, rounded panes and dialogs, and a
  header that counts machines by status. Every status keeps its symbol and
  word, so nothing depends on color.
- The details show one row per field, so a machine's key and links fit at
  80x24 without scrolling. The status takes its color.
- The layout follows the terminal's size: under 60 columns the list sits above
  the details and the footer wraps onto two rows; from 110 columns each row
  shows where the machine connects; under 60 columns or 20 rows the help line
  hides; under 20 rows the link result takes two rows instead of three.
- The no-file screen points to the user guide for the file's format.

### Documentation

- The README is now a short landing page; the full reference moved to
  [the user guide](docs/guide.md). New guides cover
  [the workflow](docs/workflow.md) and [testing](docs/testing.md), and the
  roadmap and validation log for Tasks 1-18 moved to
  [the archive](docs/archive/).

## 0.2.2 - 2026-10-21

Ctrl+C, large-key and status fixes, and security updates for development and
CI. Tagged privately.

### Security

- CI uses uv 0.13.4, and builds require `uv_build` 0.13.4 or later. uv 0.13.4
  removes emSign ECC Root CA - G3 from uv's bundled CA certificates after that
  root's intermediate keys were compromised
  ([GHSA-hq85-5cpj-mr62](https://github.com/astral-sh/uv/security/advisories/GHSA-hq85-5cpj-mr62)).
- Development and CI use Python 3.14.8, which fixes six CVEs in `ssl`,
  `zipfile`, `tarfile`, `urllib.request` and stringprep, and updates the
  OpenSSL bundled on Windows and macOS to 3.5.9
  ([release notes](https://www.python.org/downloads/release/python-3148/)).

### Fixed

- Ctrl+C during key setup reads as interrupted even when the tool then exits
  0, as Windows ssh can while it connects, so K no longer says "Key login
  works." or saves a direct machine's key after Ctrl+C. Workbench counts the
  Ctrl+C itself, and no later step starts. On Windows, ssh-keygen's
  passphrase prompt takes Ctrl+C as a key and exits 255, which still shows as
  that status; SSH's own prompts have not been checked.
- K refuses a key too large for the Windows install command, an RSA key over
  about 6000 bits, before it connects, instead of failing after the password
  prompt.
- A 30-second status check no longer replaces a check still running, so a
  machine whose check takes longer than 30 seconds leaves Checking. R stays
  dimmed until the alias checks of the last startup or R have reported, so
  pressing it repeatedly no longer starts a second set of `ssh -G` processes
  beside the first.

## 0.2.1 - 2026-10-21

Key setup fixes from use on real machines. Tagged privately.

### Fixed

- K on a Windows target no longer prints PowerShell's "Preparing modules for
  first use." progress record as XML after "key installed.".
- A commented-out copy of the key in `authorized_keys` no longer counts as
  installed; K adds the key.
- Ctrl+C during key setup reads "Key setup interrupted.", or "The key was
  installed, but the login test was interrupted.", instead of an exit status
  such as 4294967295. On Windows, ssh-keygen exits 255 after Ctrl+C at its
  passphrase prompt, which still shows as that status, and ssh can exit 0,
  which reads as success.
- When an alias's login test passes with a key its SSH config doesn't name, the
  result says SSH may have used another key and gives the `IdentityFile` line
  to add.
- A direct machine's new key is saved only after its login test passes, so a
  key that doesn't work no longer becomes the only key Connect offers.

## 0.2.0 - 2026-10-21

Machines replace projects: add, edit and delete them in Workbench, with live
status, key login setup and exported aliases. Tagged privately.

### Added

- Machines replace projects. Each machine connects through an SSH `alias`, or
  directly by `addresses` with an optional `user`, `port` and per-machine `key`,
  so it needs no SSH config. Schema 2 files hold a `machines` array; the README
  describes every field.
- Machines can have any number of named web links. O opens the only link, or a
  list to choose from when there are several; Escape closes the list.
- The details pane shows how each machine connects, and status lines name the
  machine they belong to.
- A adds, E edits and X deletes machines in a form that checks every value with
  the file's own rules. The first save creates the machine file and its folder.
- The add form suggests the `Host` names from your SSH config, following its
  `Include` lines.
- Live status: each machine shows Checking, Online (with the address that
  answered), Offline or Can't check, as a symbol and a word with color on top.
  Checks run at startup, on R and every 30 seconds in the background.
- C on a machine with addresses uses the first address the latest check
  found online.
- Renamed aliases are caught: an alias machine whose `Host` entry is gone
  shows Alias not found and can't connect. When exactly one new `Host` name
  points at the same host, user and port, U updates the machine. Aliases that
  are not literal `Host` names are marked "not in your SSH config".
- K sets up key login: pick a key from the SSH folder or create one with
  `ssh-keygen`, install its public half on a POSIX or Windows OpenSSH target
  with one fixed command, and confirm key-only login. A direct machine saves
  the key; for an alias Workbench shows the `IdentityFile` line to add.
- Exported aliases: a direct machine with `export_alias = true` (a
  checkbox in the form) gets a `Host <id>` block in Workbench's own
  `ssh-workbench.config`, so `ssh <id>` works in any terminal. After a save,
  Workbench offers to add `Include ssh-workbench.config` to your SSH config.

### Changed

- The default file is now `machines.toml` in the same folder; `projects.toml`
  is no longer read. Rename it: schema 1 files still load, with `repository`
  and `documentation` as links named "Repository" and "Documentation".
- R and D are replaced by O. C and O are dimmed when nothing is selected, and O
  when a machine has no links.
- A folder given with `--config` or found at the default path is reported as
  "expected a file, got a directory", instead of "permission denied" or the
  start screen.
- `--help` prints the default path on its own line, and the empty-file screen
  no longer suggests restarting with `--config`.
- Workbench now writes its machine file when you add, edit or delete a machine.
  Saving keeps the previous file as `machines.toml.bak`, replaces the file in
  one step, and drops comments and hand formatting after asking once.
- R is labelled Check in the footer, so eight keys fit 60 columns.
- Workbench keeps a state file per computer next to the machine file,
  `machines.state.<computer>.json`, with the `Host` names it saw and where
  each alias pointed. Deleting it is safe.

### Security

- Every SSH command puts `--` before the destination, and every value is
  rechecked just before launch.
- Direct machines use `HostKeyAlias` with the machine's ID, so you confirm one
  host key per machine whichever address is used. Keys already recorded under
  an address don't carry over, so the first connection asks once.
- A machine's key is offered with `IdentitiesOnly`, so SSH skips the other
  keys in your agent and the default keys.
  Workbench passes the key's path to SSH and never opens the file.
- A save or delete never overwrites a machine file that changed on disk since
  Workbench loaded it; it reloads the list and keeps your unsaved change so you
  can try again. A read-only machine file is never replaced.
- Workbench's own network traffic is the status checks: DNS lookups for host
  names and one TCP connection to each checked address's SSH port, closed
  without sending anything. `ssh -G` resolves aliases at startup and on R
  only, never on the timer; it evaluates your whole SSH config, including
  `Match exec` lines.
- Workbench changes your SSH config only after you press Y, and only by
  adding one `Include` line at the top, after keeping a copy as
  `config.ssh-workbench.bak`. Values in its generated file are quoted or
  refused.
- Key setup runs two fixed remote commands in the handed-off terminal, the
  install and `exit`; their only variable part is a public key line checked
  for type, base64 and a safe comment. Workbench reads only `.pub` files and
  never opens a private key.
- To suggest aliases, only `Host` and `Include` lines of your SSH config are
  read; Workbench never
  opens an included file named like a key, `known_hosts` or `authorized_keys`,
  and changes the config only by the one confirmed `Include` line.

### Development

- Builds use `uv_build` 0.13 and CI uses uv 0.13.3, which removes the build
  warning about the backend's version range.
- Tests, fixtures and the package check share one list of guarded process,
  network and browser entry points. The installed-wheel checks moved from
  strings in `scripts/check_package.py` into `scripts/package_smoke.py`.

### Known limitations

- Tested on Windows 11 in Windows Terminal and on Linux Mint 22.3 in a
  terminal reached over SSH; CI runs the tests on Ubuntu. macOS is untested
  and cannot open links, and links on a Linux desktop are untested.
- Your SSH config still applies to a direct machine's address. A matching
  `Host` entry with `StrictHostKeyChecking yes` makes the first connection
  fail instead of asking; the README shows the one-time fix.
- The key login test can pass with another key SSH offers: any key
  `ssh <alias>` would use, or one named in a `Host` entry that matches a direct
  machine's address.
- Requires Python 3.14 or later, which uv installs when needed.

## 0.1.0 - 2026-10-20

First usable release, tagged privately.

### Added

- A project list read from a TOML file: the per-user default file, or another
  file given with `--config PATH`. UTF-8 with or without a byte-order mark is
  accepted. Configuration errors exit with status 2 before the screen starts and
  never print the file's path or values.
- A details pane with each project's ID, name, SSH alias and optional repository
  and documentation links, shown literally with control characters escaped.
- C connects to the selected project through the system OpenSSH client in the
  same terminal, then returns to the list with the same project selected and the
  exit status shown.
- R and D open the repository and documentation links in the system browser on
  Windows and on Linux desktops with GIO.
- Keyboard navigation, clickable footer actions, Q and Ctrl+Q to quit, and
  `--help` and `--version`. `--help` shows where the default file lives.

### Security

- The alias reaches SSH as one argument without a shell, and is rechecked just
  before launch. Authentication and host-key checks stay with OpenSSH.
- On Windows, only absolute `PATH` entries supply `ssh.exe`, so a copy in the
  current folder never runs.
- Links are rechecked before opening, passed on unchanged, and never fall back
  to a terminal browser.

### Known limitations

- Tested on Windows 11 in Windows Terminal. Linux is covered by automated tests
  only. macOS is untested and cannot open links.
- The projects file is edited by hand, and changes take effect on restart.
- Requires Python 3.14 or later, which uv installs when needed.
