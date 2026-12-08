# Testing

The gate is the `checks` job in [CI](../.github/workflows/ci.yml); it runs
headless. This page is the manual checks in a real terminal that it cannot
replace. Look captures from `scripts/capture_look.py` do not replace them
either. Write what you saw, not what should happen, in
[the validation log](validation.md), with what was not checked.

## Manual checks in a real terminal

Use Ghostty on Linux or Microsoft Windows Terminal on Windows. A Windows
Terminal run is needed only for a change to the terminal handoff
(`App.suspend` and the return to the app), to key handling, or to the Windows
key-install script; otherwise the Windows CI runner is the Windows coverage.

Without isolation, a run loads and can change your real machine file, runs
`ssh -G` on your real SSH config and checks every port. In a separate shell,
point Workbench at ignored folders first. In bash:

```bash
export APPDATA="$PWD/.local/manual/appdata"
export XDG_CONFIG_HOME="$PWD/.local/manual/xdg"
export SSH_WORKBENCH_SSH_DIR="$PWD/.local/manual/ssh"
```

In PowerShell:

```powershell
$env:APPDATA = "$PWD\.local\manual\appdata"
$env:XDG_CONFIG_HOME = "$PWD\.local\manual\xdg"
$env:SSH_WORKBENCH_SSH_DIR = "$PWD\.local\manual\ssh"
```

If everything is grey, the shell has `NO_COLOR` set (coding agents set it):
`unset NO_COLOR` in bash, `Remove-Item Env:NO_COLOR` in PowerShell.

Each check script stands in only for the boundary it checks: SSH in
`check_terminal.py`, the browser in `check_links.py`, `ssh-keygen` and SSH
in `check_keys.py`. A check against a real SSH target or a real URL needs
Jadon's approval for that target by name.

### App smoke check

```text
uv run --locked ssh-workbench --config examples/machines.example.toml
```

- Colors, the cyan `▌` marker, the selection band and the bold name draw at
  80x24; ? opens the key panel and closes it again.
- Resize live from 160x50 down to 40x16 and back, once with a form open (E,
  then Escape): nothing overlaps or is cut. Windows Terminal will not go
  narrower than about 47 columns.
- A opens the form over a darkened screen; Tab moves the `▌` without moving
  text. X shows the delete question; N keeps the machine.
- Quit with Q, run again and quit with Ctrl+Q: each time the shell prompt,
  echo and keys work normally.
- The Include question needs a save: copy `examples/machines.example.toml`
  to `.local/manual/machines.toml`, run with `--config` on the copy, E on
  Studio box, tick `export`, Ctrl+S twice. N changes nothing.

### Terminal handoff: `scripts/check_terminal.py`

```text
uv run --locked python scripts/check_terminal.py
```

Each fictional machine runs a local child instead of SSH. Do not press K:
this fixture does not replace key setup, so K starts the real `ssh-keygen`.
Send one key at a time and wait for the screen; keys typed during the
handoff can run as shortcuts when the child exits.

1. C, type `return`: status 0, same machine selected, list focused, arrows
   work. The child reports a terminal on stdin, stdout and stderr.
2. Tab to the details pane, C, `return`: status 7, and Down still works.
3. C, Ctrl+C: status 130. C, Ctrl+C twice: the child keeps running.
4. The three simulated failures each show their message and allow another C.
5. Quit with Q, then with Ctrl+Q in a second run: the shell works each time.

This does not check SSH's own authentication or networking.

### Links: `scripts/check_links.py`

```text
uv run --locked python scripts/check_links.py
```

At 80x24, every opener is substituted. Press O on each case from the list and
from the details: the long case wraps inside the status area. On the picker
case, O opens the list: Enter opens the first link, Down then Enter the
second, and Escape closes it with the same selection and focus. Last, on the
blocked case, press O, then quit: the process exits at once.

### Key setup: `scripts/check_keys.py`

```text
uv run --locked python scripts/check_keys.py
```

Select a machine and press K; local children stand in for `ssh-keygen` and
SSH, with fictional keys in a temporary folder (`--help` lists the options).
Run once with every step succeeding, once with `--test-status 255`, and
press Ctrl+C once at each child: every run ends in a result line and the
terminal works after each handoff. Look at the picker at 80x24, 60x20 and
40x16: the marker follows Up and Down, Tab, Down, Space switches the system,
and the hint row stays last.

### Login shells: `scripts/check_shells.py`

```text
uv run --locked python scripts/check_shells.py | sh -s
uv run --locked python scripts/check_shells.py | ssh <approved target> sh -s
```

The script it prints runs the key install command from each login shell, with
a temporary HOME and a fictional key; read each shell's result. A real machine
needs Jadon's approval by name.
