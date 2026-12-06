"""Properties: --help prints any default machine path, whatever stdout's
encoding, shows none of its control characters, and its escapes decode back to
the path."""

import io
import re
import sys

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench import cli

# No surrogates or NUL (an environment value cannot hold them), no "/" inside a
# component and no backslash, so every backslash in help starts an escape.
component_chars = st.characters(
    exclude_categories=["Cs"], exclude_characters=["\x00", "/", "\\"]
)
components = st.text(component_chars, min_size=1, max_size=8).filter(
    lambda name: name not in {".", ".."}
)
roots = st.lists(components, min_size=1, max_size=3).map(
    lambda names: "/fictional-root/" + "/".join(names)
)
encodings = st.sampled_from(["utf-8", "ascii", "cp1252", "latin-1", "cp437", "cp932"])

ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[ntr])")
NAMED = {"n": "\n", "t": "\t", "r": "\r"}


def unescape(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        code = match.group(1)
        return NAMED[code] if code in NAMED else chr(int(code[1:], 16))

    return ESCAPE.sub(one, text)


def run_help(root: str, encoding: str) -> tuple[object, str]:
    """main(["--help"]) with XDG_CONFIG_HOME=root and a strict stdout."""
    buffer = io.BytesIO()
    stdout = io.TextIOWrapper(buffer, encoding=encoding, errors="strict", newline="")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cli.sys, "platform", "linux")
        mp.setenv("XDG_CONFIG_HOME", root)
        mp.setenv("COLUMNS", "10000")
        mp.setattr(sys, "stdout", stdout)
        try:
            cli.main(["--help"])
        except SystemExit as exit_:
            code = exit_.code
        except UnicodeEncodeError as error:
            code = f"UnicodeEncodeError: {error}"
        else:
            code = "returned without exiting"
        stdout.flush()
    return code, buffer.getvalue().decode(encoding)


@given(root=roots, encoding=encodings)
def test_help_succeeds_for_any_default_path_in_any_stdout_encoding(
    root: str, encoding: str
) -> None:
    code, _ = run_help(root, encoding)
    assert code == 0


@given(root=roots)
def test_help_shows_no_control_character_from_the_default_path(root: str) -> None:
    code, output = run_help(root, "utf-8")
    assert code == 0
    shown = [c for c in output if c != "\n" and not c.isprintable()]
    assert shown == []


@given(root=roots, encoding=encodings)
def test_help_escapes_decode_back_to_the_default_path(root: str, encoding: str) -> None:
    code, output = run_help(root, encoding)
    assert code == 0
    assert root + "/ssh-workbench/" in unescape(output)
