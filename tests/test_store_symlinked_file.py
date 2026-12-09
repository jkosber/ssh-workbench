"""Saving through a symbolic link writes the link's target and keeps the link
(roadmap backlog, from Task 9).

Fictional machine files in temporary folders. Where this account may not create
links (some Windows accounts), each test is skipped: a stand-in would have to
replace the link resolution under test.
"""

import os
import tempfile
from pathlib import Path

import pytest

from ssh_workbench.config import Machine, format_machines, read_machines
from ssh_workbench.store import SaveError, backup_path, save_machines

OLD = [Machine("lab", "Lab", addresses=("192.0.2.10",))]
NEW = [Machine("lab", "Lab", addresses=("192.0.2.11",))]
# A relative link names its target with the system's own separator.
REAL = os.path.join("real", "machines.toml")


def link(pointer: str, at: Path) -> None:
    try:
        os.symlink(pointer, at)
    except OSError:
        pytest.skip("this account may not create symbolic links")


def snapshot(folder: Path) -> dict[str, str | bytes]:
    return {
        item.relative_to(folder).as_posix(): (
            "-> " + os.readlink(item) if item.is_symlink() else item.read_bytes()
        )
        for item in sorted(folder.rglob("*"))
        if item.is_symlink() or item.is_file()
    }


@pytest.mark.parametrize(
    "pointer", ["relative", "absolute", "relative chain", "absolute chain"]
)
def test_a_save_through_a_link_writes_the_target_and_keeps_the_link(
    pointer: str,
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "real").mkdir()
        target = root / "real" / "machines.toml"
        target.write_text(format_machines(OLD), encoding="utf-8")
        if os.name == "posix":
            target.chmod(0o640)
        mode = target.stat().st_mode
        path = root / "machines.toml"
        hop = root / "hop.toml"
        if pointer == "relative":
            link(REAL, path)
        elif pointer == "absolute":
            link(str(target), path)
        elif pointer == "relative chain":
            link(REAL, hop)
            link("hop.toml", path)
        else:
            link(str(target), hop)
            link(str(hop), path)
        links = {item: os.readlink(item) for item in (path, hop) if item.is_symlink()}
        _, loaded = read_machines(path)

        text = save_machines(path, NEW, loaded)

        assert {item: os.readlink(item) for item in links if item.is_symlink()} == links
        assert target.read_bytes() == text.encode("utf-8")
        assert target.stat().st_mode == mode
        assert backup_path(path) == root / "machines.toml.bak"
        assert backup_path(path).read_bytes() == format_machines(OLD).encode()
        assert sorted(item.name for item in (root / "real").iterdir()) == [
            "machines.toml"
        ]
        assert read_machines(path) == (NEW, text)


def test_a_regular_file_is_saved_without_resolving_its_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "machines.toml"
        path.write_text(format_machines(OLD), encoding="utf-8")
        _, loaded = read_machines(path)
        resolved: list[str] = []
        real_realpath = os.path.realpath

        def recording(name, *args, **kwargs):
            resolved.append(os.fspath(name))
            return real_realpath(name, *args, **kwargs)

        monkeypatch.setattr(os.path, "realpath", recording)

        text = save_machines(path, NEW, loaded)

        monkeypatch.undo()
        assert str(path) not in resolved
        assert not path.is_symlink()
        assert path.read_bytes() == text.encode("utf-8")
        assert backup_path(path).read_bytes() == format_machines(OLD).encode()


def test_a_dangling_link_creates_its_target_when_the_folder_exists() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "real").mkdir()
        path = root / "machines.toml"
        link(REAL, path)
        pointer = os.readlink(path)

        text = save_machines(path, NEW, None)

        assert path.is_symlink() and os.readlink(path) == pointer
        assert (root / "real" / "machines.toml").read_bytes() == text.encode("utf-8")
        assert snapshot(root) == {
            "machines.toml": "-> " + pointer,
            "real/machines.toml": text.encode("utf-8"),
        }


def test_a_dangling_link_without_its_folder_is_a_save_error() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "machines.toml"
        link(REAL, path)
        before = snapshot(root)

        with pytest.raises(SaveError) as caught:
            save_machines(path, NEW, None)

        assert str(caught.value) == "Could not save the machine file: could not write."
        assert snapshot(root) == before
        assert sorted(item.name for item in root.iterdir()) == ["machines.toml"]


def test_a_link_loop_is_a_save_error_and_nothing_is_written() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "machines.toml"
        link("other.toml", path)
        link("machines.toml", root / "other.toml")
        before = snapshot(root)

        with pytest.raises(SaveError) as caught:
            save_machines(path, NEW, None)

        assert str(caught.value) == "Could not save the machine file: could not write."
        assert snapshot(root) == before


def test_a_link_to_a_folder_is_a_save_error_and_nothing_is_written() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "real").mkdir()
        path = root / "machines.toml"
        link("real", path)
        before = snapshot(root)

        with pytest.raises(SaveError) as caught:
            save_machines(path, NEW, None)

        assert str(caught.value) == (
            "Could not save the machine file: expected a file, got a directory."
        )
        assert snapshot(root) == before
