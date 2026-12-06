"""Properties: a NUL byte ends an SSH config line, as it does for OpenSSH.

Whatever sits after the first NUL of a Host or Include line, in the config or in
a file it includes, host_names never raises and returns the same names as for the
same files with every line cut at its first NUL. Fictional names and temporary
folders only; no Include word starts with ~ or names an absolute path.
"""

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.sshconfig import host_names

INCLUDED = ("inc-a", "inc-b", "sub/inc-c")
NAMES = st.sampled_from(
    ["alpha", "beta", "garden-host", "lab.example", "studio_2", "x", "9web"]
)
TARGETS = st.sampled_from(
    ["inc-a", "inc-b", "inc-*", "inc-?", "sub/*", "sub/inc-c", "*", "sub/inc-*"]
)
OTHER = st.sampled_from(["*", "!beta", "al*", "#note", '"quoted name"', "a=b"])
# What can follow a NUL directly: a path part with a wildcard makes the word
# before the NUL a folder name.
AFTER_NUL = st.sampled_from(["/*", "/inc-?", "sub/*", "/x/inc-*", "", " beta", "*"])
JUNK = st.text(alphabet='abc-_.*?/ \t=#"\x00', max_size=12)


@st.composite
def line(draw) -> str:
    keyword = draw(
        st.sampled_from(["Include", "Host", "include", "host", "HOST", "User", "Port"])
    )
    separator = draw(st.sampled_from([" ", "\t", " = ", "=", "  "]))
    words = draw(st.lists(st.one_of(NAMES, TARGETS, OTHER), min_size=0, max_size=4))
    text = draw(st.sampled_from(["", " ", "\t"])) + keyword + separator
    text += draw(st.sampled_from([" ", "\t"])).join(words)
    if draw(st.integers(0, 3)):
        # Put a NUL anywhere in the line, then anything after it.
        cut = draw(st.integers(0, len(text)))
        tail = draw(st.lists(st.one_of(NAMES, TARGETS, OTHER, JUNK), max_size=4))
        text = text[:cut] + "\x00" + draw(AFTER_NUL) + " ".join(tail)
    return text


FILE = st.lists(line(), max_size=6)


def write_tree(folder: Path, files: dict[str, list[str]], cut: bool) -> None:
    for name, lines in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if cut:
            lines = [entry.split("\x00", 1)[0] for entry in lines]
        path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


TREES = st.fixed_dictionaries({"config": FILE, **dict.fromkeys(INCLUDED, FILE)})


@settings(max_examples=50)
@given(TREES)
def test_no_nul_anywhere_in_a_line_makes_host_names_raise(
    files: dict[str, list[str]],
) -> None:
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / ".ssh"
        write_tree(folder, files, cut=False)

        try:
            names = host_names(folder)
        except Exception as error:  # noqa: BLE001 - the property checks for none
            raise AssertionError(f"host_names raised {error!r}") from None

        assert all("\x00" not in name for name in names)


@settings(max_examples=50)
@given(TREES)
def test_names_are_those_of_the_lines_cut_at_their_first_nul(
    files: dict[str, list[str]],
) -> None:
    with tempfile.TemporaryDirectory() as root:
        raw = Path(root) / "raw" / ".ssh"
        cut = Path(root) / "cut" / ".ssh"
        write_tree(raw, files, cut=False)
        write_tree(cut, files, cut=True)

        try:
            names = host_names(raw)
        except Exception as error:  # noqa: BLE001 - the property checks for none
            raise AssertionError(f"host_names raised {error!r}") from None

        assert names == host_names(cut)
        assert len(names) == len(set(names))
        assert all("\x00" not in name for name in names)
