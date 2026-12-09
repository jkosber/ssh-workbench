"""Invariants of store.save_machines, on fictional machine files in temporary folders.

The outside-change check, the backup and the atomic replace decide what is on
disk after every save, failed or not; these tests state that for every drawn
input, every single failure point and every step of a save.
"""

import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    is_valid_address,
    is_valid_key_path,
    read_machine_text,
    read_machines,
)
from ssh_workbench.store import FileChangedError, SaveError, save_machines

FILE = "machines.toml"
BACKUP = "machines.toml.bak"
TEMPORARY = re.compile(r"\.machines\.toml(\.bak)?\..+\.tmp")

LOWER = "abcdefghijklmnopqrstuvwxyz"
ALNUM = LOWER + LOWER.upper() + "0123456789"
IDS = st.lists(
    st.text(LOWER[:6] + "0129", min_size=1, max_size=4), min_size=1, max_size=3
).map("-".join)
ALIASES = st.builds(
    str.__add__, st.sampled_from(ALNUM), st.text(ALNUM + "._-", max_size=10)
)
USERS = st.builds(
    str.__add__, st.sampled_from(ALNUM + "_"), st.text(ALNUM + "._-", max_size=8)
)
# Any text that is not blank, control characters and line breaks included.
NAMES = st.text(min_size=1, max_size=12).filter(str.strip)
# A link name is one line.
LINK_NAMES = NAMES.filter(lambda name: name.splitlines() == [name])
LABELS = st.builds(
    lambda first, middle: first + middle + first,
    st.sampled_from(LOWER[:8]),
    st.text(LOWER[:8] + "09-", max_size=6),
)
HOSTNAMES = st.lists(LABELS, min_size=1, max_size=3).map(".".join)
ADDRESSES = st.one_of(st.ip_addresses().map(str), HOSTNAMES).filter(is_valid_address)
KEYS = st.one_of(
    st.lists(
        st.builds(
            str.__add__, st.sampled_from(ALNUM), st.text(ALNUM + "_.-", max_size=7)
        ),
        min_size=1,
        max_size=3,
    ).map(lambda parts: "~/" + "/".join(parts)),
    st.sampled_from(["/srv/fictional/id_garden", "C:\\fictional\\keys\\id_lab"]),
).filter(is_valid_key_path)
URLS = st.builds(
    lambda host, rest: f"https://{host}/{rest}",
    HOSTNAMES,
    st.text(LOWER[:8] + "09/_-", max_size=10),
)


@st.composite
def machines_with(draw, identifier: str) -> Machine:
    name = draw(NAMES)
    links = tuple(
        Link(link_name, url)
        for link_name, url in draw(
            st.lists(st.tuples(LINK_NAMES, URLS), max_size=2, unique_by=lambda t: t[0])
        )
    )
    if draw(st.booleans()):
        return Machine(identifier, name, alias=draw(ALIASES), links=links)
    return Machine(
        identifier,
        name,
        user=draw(st.none() | USERS),
        addresses=tuple(draw(st.lists(ADDRESSES, min_size=1, max_size=3, unique=True))),
        port=draw(st.none() | st.integers(1, 65535)),
        key=draw(st.none() | KEYS),
        links=links,
        export_alias=draw(st.booleans()),
    )


MACHINE_LISTS = st.lists(IDS, max_size=3, unique=True).flatmap(
    lambda ids: st.tuples(*(machines_with(i) for i in ids)).map(list)
)
# A machine file as an editor may have left it: Workbench's own layout, with
# Windows line endings or a byte-order mark, a hand comment, or any bytes.
FILE_BYTES = st.one_of(
    MACHINE_LISTS.map(lambda m: format_machines(m).encode()),
    MACHINE_LISTS.map(lambda m: format_machines(m).replace("\n", "\r\n").encode()),
    MACHINE_LISTS.map(lambda m: ("\ufeff# notes\n" + format_machines(m)).encode()),
    st.binary(max_size=40),
)

# Drawing machine lists is the slow part; these tests take a share of the
# profile's examples (the gate's 100, or explore's 1000).
HALF = settings(max_examples=settings.default.max_examples // 2)
THIRD = settings(max_examples=settings.default.max_examples // 3)

MACHINES = [Machine("mint", "Mint", alias="mint-host")]
ORIGINAL = b"# Hand-written notes\r\nschema_version = 2\r\nmachines = []\r\n"
OLD_BACKUP = b"schema_version = 2\nmachines = []\n# an older backup\n"
# Snapshots read with the real method while a test wraps Path.read_bytes.
READ_BYTES = Path.read_bytes


def contents(folder: Path) -> dict[str, bytes]:
    if not folder.exists():
        return {}
    return {path.name: READ_BYTES(path) for path in folder.iterdir()}


def stamped(folder: Path) -> dict[str, tuple[bytes, int]]:
    """Every file's bytes and modification time, to see a write that kept bytes."""
    return {
        path.name: (READ_BYTES(path), path.stat().st_mtime_ns)
        for path in folder.iterdir()
    }


@HALF
@given(MACHINE_LISTS)
def test_load_after_save_returns_the_machines_and_the_saved_text(
    machines: list[Machine],
) -> None:
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "new" / FILE

        text = save_machines(path, machines, None)

        assert text == format_machines(machines)
        assert path.read_bytes() == text.encode("utf-8")
        assert read_machines(path) == (machines, text)
        # The returned text is what the app passes as expected next time.
        assert save_machines(path, machines, text) == text


@HALF
@given(
    initial=st.none() | FILE_BYTES,
    old_backup=st.none() | st.binary(max_size=12),
    choice=st.sampled_from(["none", "loaded", "edited", "other"]),
    other=st.text(max_size=20),
    machines=MACHINE_LISTS,
)
def test_only_the_loaded_text_lets_a_save_write(
    initial: bytes | None,
    old_backup: bytes | None,
    choice: str,
    other: str,
    machines: list[Machine],
) -> None:
    """A file that cannot be read, or whose text is not the expected text,
    leaves every byte and modification time in the folder as it was."""
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root)
        path = folder / FILE
        if initial is not None:
            path.write_bytes(initial)
        if old_backup is not None:
            (folder / BACKUP).write_bytes(old_backup)
        try:
            loaded = read_machine_text(path) if initial is not None else None
            readable = True
        except ConfigError:
            loaded, readable = None, False
        expected = {
            "none": None,
            "loaded": loaded,
            "edited": (loaded or "") + "\n# edited elsewhere\n",
            "other": other,
        }[choice]
        before = stamped(folder)

        if not readable:
            with pytest.raises(SaveError) as caught:
                save_machines(path, machines, expected)
            assert type(caught.value) is SaveError
            assert stamped(folder) == before
        elif loaded != expected:
            with pytest.raises(FileChangedError):
                save_machines(path, machines, expected)
            assert stamped(folder) == before
        else:
            text = save_machines(path, machines, expected)
            assert text == format_machines(machines)
            if text == loaded:
                assert stamped(folder) == before
            else:
                assert path.read_bytes() == text.encode("utf-8")
                assert (folder / BACKUP).exists() == (
                    initial is not None or old_backup is not None
                )
                if initial is not None:
                    assert (folder / BACKUP).read_bytes() == initial


@THIRD
@given(
    initial=st.none() | FILE_BYTES.filter(lambda data: b"\xff" not in data),
    pool=st.lists(MACHINE_LISTS, min_size=1, max_size=3),
    order=st.lists(st.integers(0, 2), min_size=1, max_size=5),
)
def test_a_chain_of_saves_keeps_two_files_and_the_last_replaced_bytes(
    initial: bytes | None, pool: list[list[Machine]], order: list[int]
) -> None:
    """Each save that changes the text moves the bytes it replaces to the
    backup; a save of the same text writes nothing; no other name remains."""
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root)
        path = folder / FILE
        model: dict[str, bytes] = {}
        expected = None
        if initial is not None:
            path.write_bytes(initial)
            try:
                expected = read_machine_text(path)
            except ConfigError:
                return
            model[FILE] = initial
        for index in order:
            machines = pool[index % len(pool)]
            before = stamped(folder)

            text = save_machines(path, machines, expected)

            assert text == format_machines(machines)
            if text == expected:
                assert stamped(folder) == before
            else:
                if FILE in model:
                    model[BACKUP] = model[FILE]
                model[FILE] = text.encode("utf-8")
            assert contents(folder) == model
            expected = text


class Faults:
    """Wraps each file-system step of a save: records the folder before it and
    raises error at step fail_at."""

    def __init__(
        self, folder: Path, fail_at: int | None, error: BaseException | None
    ) -> None:
        self.folder = folder
        self.fail_at = fail_at
        self.error = error
        self.steps: list[str] = []
        self.states: list[dict[str, bytes]] = []

    def step(self, name: str) -> None:
        self.states.append(contents(self.folder))
        index = len(self.steps)
        self.steps.append(name)
        if index == self.fail_at:
            assert self.error is not None
            raise self.error


class Handle:
    def __init__(self, real, faults: Faults) -> None:
        self.real = real
        self.faults = faults

    def __enter__(self) -> Handle:
        self.real.__enter__()
        return self

    def __exit__(self, *details: object) -> None:
        self.real.__exit__(*details)

    def write(self, data: bytes) -> int:
        self.faults.step("write")
        return self.real.write(data)

    def flush(self) -> None:
        self.faults.step("flush")
        self.real.flush()

    def fileno(self) -> int:
        return self.real.fileno()


@contextmanager
def injected(faults: Faults) -> Iterator[Faults]:
    """Every call a save makes that creates, writes, syncs, renames or reads
    for the backup goes through faults.step first."""
    import shutil

    real_mkstemp = tempfile.mkstemp
    real_fdopen = os.fdopen
    real_fsync = os.fsync
    real_copymode = shutil.copymode
    real_replace = os.replace
    real_mkdir = Path.mkdir
    real_read_bytes = Path.read_bytes

    def wrap(name, real):
        def wrapped(*args, **kwargs):
            faults.step(name)
            return real(*args, **kwargs)

        return wrapped

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tempfile, "mkstemp", wrap("mkstemp", real_mkstemp))
        patch.setattr(
            os, "fdopen", lambda *a, **k: Handle(real_fdopen(*a, **k), faults)
        )
        patch.setattr(os, "fsync", wrap("fsync", real_fsync))
        patch.setattr(shutil, "copymode", wrap("copymode", real_copymode))
        patch.setattr(os, "replace", wrap("replace", real_replace))
        patch.setattr(Path, "mkdir", wrap("mkdir", real_mkdir))
        patch.setattr(Path, "read_bytes", wrap("read_bytes", real_read_bytes))
        yield faults


STATES = ["no-file", "file", "file-and-backup"]
ERRORS = {
    "disk-full": (OSError(28, "fictional"), "could not write"),
    "denied": (PermissionError(13, "fictional"), "permission denied"),
    "interrupt": (KeyboardInterrupt(), None),
}


def prepare(root: Path, state: str) -> tuple[Path, str | None]:
    folder = root / "machines"
    path = folder / FILE
    if state == "no-file":
        return path, None
    folder.mkdir()
    path.write_bytes(ORIGINAL)
    if state == "file-and-backup":
        (folder / BACKUP).write_bytes(OLD_BACKUP)
    return path, read_machine_text(path)


def step_count(state: str) -> list[str]:
    with tempfile.TemporaryDirectory() as root:
        path, expected = prepare(Path(root), state)
        with injected(Faults(path.parent, None, None)) as faults:
            save_machines(path, MACHINES, expected)
        return faults.steps


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("kind", list(ERRORS))
def test_a_save_failing_at_any_single_step_leaves_the_file_whole(
    state: str, kind: str
) -> None:
    """Whichever step fails before the new file is in place, the machine file
    holds its old bytes (or is still absent), the backup holds the old backup,
    no temporary file remains, and the same save then succeeds. The backup's
    replace comes last: when it fails, the save stands with the new file, the
    old backup stays, and the caller is told so once."""
    steps = step_count(state)
    write = ["mkstemp", "write", "flush", "fsync"]
    if state == "no-file":
        assert steps == ["mkdir", *write, "replace"]
    else:
        mode = ["copymode"] if os.name == "posix" else []
        assert steps == [
            "mkdir",
            "read_bytes",
            *write,
            *write,
            *mode,
            "replace",
            "replace",
        ]
    error, reason = ERRORS[kind]
    new = format_machines(MACHINES)
    for fail_at in range(len(steps)):
        # Only the backup's replace, the last step, comes after the new file.
        saved = state != "no-file" and fail_at == len(steps) - 1
        with tempfile.TemporaryDirectory() as root:
            path, expected = prepare(Path(root), state)
            before = contents(path.parent)
            stale: list[str] = []

            def save() -> str:
                return save_machines(
                    path,
                    MACHINES,
                    expected,
                    backup_failed=lambda: stale.append("stale"),
                )

            with injected(Faults(path.parent, fail_at, error)):
                if reason is None:
                    with pytest.raises(KeyboardInterrupt):
                        save()
                elif saved:
                    assert save() == new
                else:
                    with pytest.raises(SaveError) as caught:
                        save()
                    assert str(caught.value) == (
                        f"Could not save the machine file: {reason}."
                    )

            after = contents(path.parent)
            assert set(after) <= {FILE, BACKUP}, (steps[fail_at], after)
            if saved:
                assert after.get(FILE) == new.encode("utf-8"), steps[fail_at]
            else:
                assert after.get(FILE) == before.get(FILE), steps[fail_at]
            assert after.get(BACKUP) == before.get(BACKUP), steps[fail_at]
            assert stale == (["stale"] if saved and reason else []), steps[fail_at]
            if saved:
                # The file already holds the save; saving it again changes
                # nothing.
                assert save_machines(path, MACHINES, new) == new
                want = {FILE: new.encode("utf-8")}
                if BACKUP in before:
                    want[BACKUP] = before[BACKUP]
                assert contents(path.parent) == want
                continue
            text = save_machines(path, MACHINES, expected)
            want = {FILE: text.encode("utf-8")}
            if FILE in before:
                want[BACKUP] = before[FILE]
            assert contents(path.parent) == want


@pytest.mark.parametrize("state", STATES)
def test_every_step_of_a_save_shows_the_old_or_the_new_file(state: str) -> None:
    """A crash between any two steps leaves the machine file whole, old or new,
    and the backup old or a copy of the old file; os.replace is atomic."""
    with tempfile.TemporaryDirectory() as root:
        path, expected = prepare(Path(root), state)
        before = contents(path.parent)
        new = format_machines(MACHINES).encode("utf-8")
        with injected(Faults(path.parent, None, None)) as faults:
            save_machines(path, MACHINES, expected)
        states = [*faults.states, contents(path.parent)]

        for snapshot in states:
            assert snapshot.get(FILE) in (before.get(FILE), new)
            assert snapshot.get(BACKUP) in (before.get(BACKUP), before.get(FILE))
            assert all(
                name in (FILE, BACKUP) or TEMPORARY.fullmatch(name) for name in snapshot
            ), snapshot
        assert states[-1].get(FILE) == new
        assert set(states[-1]) <= {FILE, BACKUP}
