"""Property: add_include refuses any SSH config that is a link (to a file, to
another link, or to nothing) or that its owner may not write, and then changes
no byte, link or file in the folder. Temporary folders only."""

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.exports import INCLUDE_LINE, ExportError, add_include

contents = st.binary(max_size=40).map(lambda data: b"Host fictional\n" + data)
read_only_modes = st.sampled_from([0o400, 0o440, 0o444, 0o500, 0o550, 0o555, 0o404])


def links_allowed() -> bool:
    """Creating a link needs a privilege some Windows accounts lack."""
    with tempfile.TemporaryDirectory() as temporary:
        try:
            os.symlink("anything", Path(temporary) / "link")
        except OSError:
            return False
    return True


LINKS = links_allowed()


def snapshot(folder: Path) -> dict[str, tuple[str, bytes | str]]:
    """Every entry under folder: a link's pointer, a file's bytes."""
    found: dict[str, tuple[str, bytes | str]] = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[name] = ("link", os.readlink(path))
        elif path.is_file():
            found[name] = ("file", path.read_bytes())
        else:
            found[name] = ("folder", b"")
    return found


@contextmanager
def as_link(config: Path, pointer: str, target: Path, text: bytes) -> Iterator[None]:
    """config as a link to pointer. Where this account may not create links
    (some Windows accounts), config holds the target's text and reports itself
    as a link."""
    try:
        os.symlink(pointer, config)
    except OSError:
        config.write_bytes(text)
        real = Path.is_symlink
        with mock.patch.object(
            Path, "is_symlink", lambda self: self == config or real(self)
        ):
            yield
        return
    yield


@given(
    text=contents,
    hops=st.integers(min_value=0, max_value=2),
    absolute=st.booleans(),
    dangling=st.booleans(),
    target_in_subfolder=st.booleans(),
)
def test_a_linked_config_is_refused_and_left_as_it_was(
    text: bytes, hops: int, absolute: bool, dangling: bool, target_in_subfolder: bool
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "ssh"
        place = folder / "real" if target_in_subfolder else folder
        place.mkdir(parents=True)
        target = place / "config.real"
        if not dangling:
            target.write_bytes(text)
        # config -> hop0 -> hop1 -> ... -> target
        chain = [folder / f"hop{index}" for index in range(hops if LINKS else 0)]
        for index, hop in enumerate(chain):
            nxt = chain[index + 1] if index + 1 < len(chain) else target
            os.symlink(nxt if absolute else os.path.relpath(nxt, folder), hop)
        config = folder / "config"
        first = chain[0] if chain else target
        pointer = str(first) if absolute else os.path.relpath(first, folder)
        with as_link(config, pointer, target, text):
            before = snapshot(folder)

            with pytest.raises(ExportError) as caught:
                add_include(config)

            after = snapshot(folder)
    assert str(caught.value) == (
        f"config is a link; add this line at its top yourself: {INCLUDE_LINE}"
    )
    assert after == before


@given(text=contents, mode=read_only_modes)
def test_a_read_only_config_is_refused_and_left_as_it_was(
    text: bytes, mode: int
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "ssh"
        folder.mkdir()
        config = folder / "config"
        config.write_bytes(text)
        config.chmod(mode)
        try:
            before = snapshot(folder)

            with pytest.raises(ExportError) as caught:
                add_include(config)

            after = snapshot(folder)
            still_read_only = not os.access(config, os.W_OK)
        finally:
            config.chmod(0o600)
    assert str(caught.value) == (
        f"config is read-only; add this line at its top yourself: {INCLUDE_LINE}"
    )
    assert after == before
    assert still_read_only
