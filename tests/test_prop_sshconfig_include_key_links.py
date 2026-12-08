"""Property: an Include never reads a file whose name, or whose resolved name
behind a chain of links, looks like a key file, known_hosts or authorized_keys,
whatever the Include calls it; a link chain to an ordinary name is still read.
Fictional SSH folders in temporary directories only."""

import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.sshconfig import host_names

# The module docstring's families, written out independently of the module.
KEY_LIKE = re.compile(
    r"(id_.*|.*\.(pub|pem|ppk|key)|known_hosts.*|authorized_keys.*)", re.IGNORECASE
)
TARGET_TEXT = "MARKER fictional target file\nHost from-target\n"
ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789-_."


def mixed_case(name: str) -> st.SearchStrategy[str]:
    flips = st.lists(st.booleans(), min_size=len(name), max_size=len(name))
    return flips.map(
        lambda up: "".join(c.upper() if u else c for c, u in zip(name, up))
    )


tails = st.text(ALPHABET, max_size=6)
key_names = (
    st.one_of(
        tails.map(lambda tail: "id_" + tail),
        st.tuples(
            st.text(ALPHABET, min_size=1, max_size=6),
            st.sampled_from(["pub", "pem", "ppk", "key"]),
        ).map(lambda parts: f"{parts[0]}.{parts[1]}"),
        tails.map(lambda tail: "known_hosts" + tail),
        tails.map(lambda tail: "authorized_keys" + tail),
    )
    .filter(lambda name: not name.endswith("."))
    .flatmap(mixed_case)
)
ordinary_names = st.text(ALPHABET, min_size=1, max_size=10).filter(
    lambda name: (
        not KEY_LIKE.fullmatch(name)
        and not name.endswith(".")
        and name.lower() not in ("config", "regular.conf", "keys")
    )
)


@contextmanager
def recorded_reads() -> Iterator[list[Path]]:
    """Each file host_names reads, as the path it resolves to."""
    read: list[Path] = []
    original = Path.read_bytes

    def record(path: Path) -> bytes:
        read.append(Path(os.path.realpath(path)))
        return original(path)

    with mock.patch.object(Path, "read_bytes", record):
        yield read


@contextmanager
def linked(chain: list[Path], target: Path, absolute: list[bool]) -> Iterator[None]:
    """Link chain[0] -> chain[1] -> ... -> target. Where this account may not
    create links (some Windows accounts), each link holds the target's text and
    resolves to the target, as a link to it does."""
    try:
        for index, link in enumerate(chain):
            nxt = chain[index + 1] if index + 1 < len(chain) else target
            pointer = nxt if absolute[index] else os.path.relpath(nxt, link.parent)
            os.symlink(pointer, link)
    except OSError:
        for link in chain:
            if link.is_symlink():
                link.unlink()
            link.write_bytes(target.read_bytes())
        real_resolve = Path.resolve
        stand_ins = {real_resolve(link): real_resolve(target) for link in chain}

        def resolve(self: Path, strict: bool = False) -> Path:
            found = real_resolve(self, strict)
            return stand_ins.get(found, found)

        with mock.patch.object(Path, "resolve", resolve):
            yield
        return
    yield


@given(
    data=st.data(),
    target_is_key=st.booleans(),
    chain_length=st.integers(min_value=1, max_value=3),
    target_place=st.sampled_from(["folder", "subfolder", "outside"]),
    word_form=st.sampled_from(["relative", "absolute", "tilde"]),
    nested=st.booleans(),
)
def test_an_include_reads_its_target_only_when_the_resolved_name_is_not_key_like(
    data: st.DataObject,
    target_is_key: bool,
    chain_length: int,
    target_place: str,
    word_form: str,
    nested: bool,
) -> None:
    link_names = data.draw(
        st.lists(
            ordinary_names,
            min_size=chain_length,
            max_size=chain_length,
            unique_by=str.lower,
        ),
        label="link_names",
    )
    target_name = data.draw(
        key_names
        if target_is_key
        else ordinary_names.filter(
            lambda name: name.lower() not in {n.lower() for n in link_names}
        ),
        label="target_name",
    )
    absolute = data.draw(
        st.lists(st.booleans(), min_size=chain_length, max_size=chain_length),
        label="absolute_links",
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        folder = root / ".ssh"
        folder.mkdir()
        place = {
            "folder": folder,
            "subfolder": folder / "keys",
            "outside": root / "elsewhere",
        }[target_place]
        place.mkdir(exist_ok=True)
        target = place / target_name
        target.write_text(TARGET_TEXT, encoding="utf-8")
        chain = [folder / name for name in link_names]
        word = {
            "relative": link_names[0],
            "absolute": f'"{chain[0]}"',
            "tilde": f"~/.ssh/{link_names[0]}",
        }[word_form]
        include = f"Include {word}\n"
        if nested:
            (folder / "regular.conf").write_text(
                include + "Host from-regular\n", encoding="utf-8"
            )
            config = "Include regular.conf\nHost safe-host\n"
        else:
            config = include + "Host safe-host\n"
        (folder / "config").write_text(config, encoding="utf-8")

        with linked(chain, target, absolute):
            with recorded_reads() as reads:
                names = host_names(folder)

        expected = (["from-regular"] if nested else []) + ["safe-host"]
        if not target_is_key:
            expected.insert(0, "from-target")
        real_target = Path(os.path.realpath(target))
        assert names == expected
        assert (real_target in reads) is (not target_is_key)
        assert len(reads) == len(set(reads))
