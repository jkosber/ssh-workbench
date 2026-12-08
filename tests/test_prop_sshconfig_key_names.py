"""An Include target named like a private key, a public key, known_hosts or
authorized_keys is never opened, whatever the rest of its name or the case of
its suffix.

Regression class for 82b586f: `work.pem`, `putty.PPK` and `server.key` were
read as SSH config. For any stem and any case of the key suffixes
.pub, .pem, .ppk and .key, and for any name that starts with id_, known_hosts or
authorized_keys, host_names never reads the file and lists none of its hosts,
while an ordinary include beside it is still read.
"""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.sshconfig import host_names

# Characters an Include word can carry without quoting or glob meaning.
STEM = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-+@",
    min_size=1,
    max_size=12,
)


def any_case(word: str):
    return st.tuples(*(st.sampled_from((c.lower(), c.upper())) for c in word)).map(
        "".join
    )


KEY_NAMES = st.one_of(
    st.tuples(
        STEM, st.sampled_from(("pub", "pem", "ppk", "key")).flatmap(any_case)
    ).map(lambda parts: f"{parts[0]}.{parts[1]}"),
    st.tuples(
        st.sampled_from(("id_", "known_hosts", "authorized_keys")).flatmap(any_case),
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789._-", max_size=8),
    ).map("".join),
)


@settings(max_examples=40)
@given(names=st.lists(KEY_NAMES, min_size=1, max_size=4, unique_by=str.lower))
def test_key_like_include_targets_are_never_read(names: list[str]) -> None:
    read: list[str] = []
    original = Path.read_bytes

    def spy(path: Path) -> bytes:
        read.append(path.name)
        return original(path)

    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / ".ssh"
        folder.mkdir()
        includes = "".join(f"Include {name}\n" for name in names)
        (folder / "config").write_text(
            includes + "Include other.conf\n", encoding="utf-8"
        )
        for number, name in enumerate(names):
            # Case-insensitive file systems see names that differ in case as one.
            (folder / name).write_text(f"Host leaked{number}\n", encoding="utf-8")
        (folder / "other.conf").write_text("Host fine\n", encoding="utf-8")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(Path, "read_bytes", spy)
            found = host_names(folder)

    assert found == ["fine"]
    assert sorted(read) == ["config", "other.conf"]
