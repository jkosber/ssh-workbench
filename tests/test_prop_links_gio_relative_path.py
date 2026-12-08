"""Property: O runs a gio found only on an absolute PATH entry, never one that a
relative entry (".", "", "sub", "../x") finds in or below the working folder."""

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import links
from ssh_workbench.links import LinkResult, open_link

URL = "https://example.invalid/docs?q=fictional"

# A PATH entry is a token: relative ones resolve against the working folder
# "launch"; absolute ones name a folder by its full path.
RELATIVE = {
    ".": "launch",
    "": "launch",
    "sub": "launch/sub",
    "./sub": "launch/sub",
    "sub/deeper": "launch/sub/deeper",
    "../outside": "outside",
}
ABSOLUTE = {
    "ABS0": "abs0",
    "ABS1": "abs1",
    "ABS2": "abs2",
    "ABS_LAUNCH": "launch",
    "ABS_MISSING": "missing",
}
FOLDERS = sorted({*RELATIVE.values(), *ABSOLUTE.values()} - {"missing"})

entries = st.lists(st.sampled_from([*RELATIVE, *ABSOLUTE]), max_size=6)
# os.access ignores X_OK on Windows, where every file is executable, so a
# "plain" gio, one that is not executable, can only be planted on POSIX.
KINDS = (
    ["none", "executable", "plain"] if os.name == "posix" else ["none", "executable"]
)
placements = st.fixed_dictionaries(
    {folder: st.sampled_from(KINDS) for folder in FOLDERS}
)


def plant(root: Path, placement: dict[str, str]) -> None:
    # Never executed: subprocess.run is substituted. Only the mode matters.
    for folder in FOLDERS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for folder, kind in placement.items():
        if kind != "none":
            gio = root / folder / "gio"
            gio.write_bytes(b"")
            gio.chmod(0o755 if kind == "executable" else 0o644)


def path_value(root: Path, tokens: list[str]) -> list[str]:
    return [
        str(root / ABSOLUTE[token]) if token in ABSOLUTE else token for token in tokens
    ]


def expected_gio(
    root: Path, tokens: list[str], placement: dict[str, str]
) -> str | None:
    # The first absolute entry holding an executable gio, spelled as PATH has it.
    for token in tokens:
        if token in ABSOLUTE and placement.get(ABSOLUTE[token]) == "executable":
            return os.path.join(str(root / ABSOLUTE[token]), "gio")
    return None


@given(
    tokens=entries,
    placement=placements,
    display=st.sampled_from(["DISPLAY", "WAYLAND_DISPLAY"]),
    returncode=st.sampled_from([0, 1, 7]),
)
def test_gio_runs_only_from_the_first_absolute_path_entry_that_has_it(
    tokens: list[str], placement: dict[str, str], display: str, returncode: int
) -> None:
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as mp:
        root = Path(folder).resolve()
        plant(root, placement)
        mp.chdir(root / "launch")
        mp.setattr(links.sys, "platform", "linux")
        for name in ("DISPLAY", "WAYLAND_DISPLAY"):
            mp.delenv(name, raising=False)
        mp.setenv(display, ":fixture")
        mp.setenv("PATH", os.pathsep.join(path_value(root, tokens)))
        launch = Mock(return_value=subprocess.CompletedProcess([], returncode))
        mp.setattr(links.subprocess, "run", launch)

        result = open_link(URL)

        expected = expected_gio(root, tokens, placement)
        ran = [call.args[0][0] for call in launch.call_args_list]
        if expected is None:
            assert ran == []
            assert result is LinkResult.UNAVAILABLE
        else:
            assert ran == [expected]
            assert os.path.isabs(ran[0])
            assert launch.call_args.args == ([expected, "open", "--", URL],)
            assert result is (
                LinkResult.ACCEPTED if returncode == 0 else LinkResult.FAILED
            )
