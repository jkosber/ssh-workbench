"""Property: a leading UTF-8 byte-order mark never changes how a file loads.

Windows PowerShell 5.1 and some editors prefix UTF-8 text with U+FEFF. For any
text that does not itself start with the mark, a machine file holding the mark
and then that text loads exactly as the file without the mark: the same
machines, or the same error message. Only one leading mark is dropped, as
documented. The text
ranges over valid schema 1 and schema 2 files, with either line ending, and
arbitrary text. Fictional values only.
"""

import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.config import ConfigError, load_machines

IDS = st.from_regex(r"[a-z][a-z0-9-]{0,8}", fullmatch=True)
NAMES = st.text(alphabet="Abc xyz-é", min_size=1, max_size=8)


@st.composite
def projects(draw: st.DrawFn) -> str:
    ids = draw(st.lists(IDS, min_size=1, max_size=3, unique=True))
    text = "schema_version = 1\n"
    for identifier in ids:
        name = draw(NAMES)
        text += (
            f'[[projects]]\nid = "{identifier}"\nname = "{name}"\n'
            f'ssh_alias = "{identifier}-host"\n'
        )
    return text


@st.composite
def machines(draw: st.DrawFn) -> str:
    ids = draw(st.lists(IDS, min_size=0, max_size=3, unique=True))
    if not ids:
        return "schema_version = 2\nmachines = []\n"
    text = "schema_version = 2\n"
    for number, identifier in enumerate(ids, start=10):
        text += (
            f'[[machines]]\nid = "{identifier}"\nname = "{draw(NAMES)}"\n'
            f'addresses = ["192.0.2.{number}"]\nkey = "~/.ssh/id_{identifier}"\n'
        )
    return text


TEXTS = st.one_of(
    st.one_of(projects(), machines()).flatmap(
        lambda text: st.sampled_from([text, text.replace("\n", "\r\n")])
    ),
    st.text().filter(lambda text: not text.startswith("\ufeff")),
)


def outcome(path: Path) -> object:
    try:
        return load_machines(path)
    except ConfigError as error:
        return f"ConfigError: {error}"


@given(TEXTS)
def test_a_byte_order_mark_loads_like_the_same_file_without_it(text: str) -> None:
    data = text.encode("utf-8")
    with tempfile.TemporaryDirectory() as folder:
        plain = Path(folder) / "plain.toml"
        marked = Path(folder) / "marked.toml"
        plain.write_bytes(data)
        marked.write_bytes(b"\xef\xbb\xbf" + data)

        assert outcome(marked) == outcome(plain)
