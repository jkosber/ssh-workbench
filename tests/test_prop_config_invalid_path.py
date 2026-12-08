"""A configuration path the operating system cannot take fails as a ConfigError.

Python rejects a path with an embedded NUL character with ValueError before
any file is opened. The loader reports that as the same kind of sanitized
error as every other file-read failure: the message never repeats the path,
no chained exception carries it, and nothing is created. Fictional names only.
"""

import tempfile
import traceback
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import ConfigError, load_machines

MARKER = "fictional-private"

# Separators would split a part into folders; NUL is placed by the strategy.
PART = st.text(
    alphabet=st.characters(exclude_characters="/\\\x00", exclude_categories=("Cs",)),
    max_size=6,
)


@st.composite
def nul_parts(draw: st.DrawFn) -> list[str]:
    """Folder and file names below a temporary folder, one holding a NUL."""
    parts = [MARKER + part for part in draw(st.lists(PART, min_size=1, max_size=3))]
    where = draw(st.integers(0, len(parts) - 1))
    at = draw(st.integers(0, len(parts[where])))
    parts[where] = parts[where][:at] + "\x00" + parts[where][at:]
    return parts


@given(parts=nul_parts())
def test_a_path_with_a_nul_is_a_sanitized_config_error(parts: list[str]) -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        path = root.joinpath(*parts)
        try:
            load_machines(path)
        except Exception as caught:  # noqa: BLE001 - the type is the property
            error = caught
        else:
            raise AssertionError("an impossible path loaded")

        assert type(error) is ConfigError, type(error).__name__
        assert str(error) == "configuration: invalid file path"
        assert error.__cause__ is None
        assert error.__suppress_context__
        shown = "".join(traceback.format_exception(error))
        assert MARKER not in shown
        assert "\x00" not in shown
        assert list(root.iterdir()) == []
