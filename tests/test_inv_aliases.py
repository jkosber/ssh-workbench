"""Implicit invariants of the alias state file and the rename review.

Fictional names, addresses and computers only; every file lives in a temporary
folder each example makes for itself.
"""

import copy
import json
import platform
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from hypothesis import given
from hypothesis import strategies as st
from support import wait_for

from ssh_workbench import app as app_module
from ssh_workbench.aliases import (
    AliasMemory,
    AliasRecord,
    format_state,
    load_state,
    parse_state,
    review,
    save_state,
    state_path,
)
from ssh_workbench.app import SSHWorkbenchApp, StatusSymbol
from ssh_workbench.config import Machine, format_machines, is_valid_ssh_alias
from ssh_workbench.status import AliasTarget, State

# A small pool makes names collide; the regex reaches every valid alias.
POOL = ("old-host", "old-shed", "new-host", "twin-host", "hop-host")
alias_names = st.sampled_from(POOL) | st.from_regex(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True
)
any_text = st.text(st.characters(exclude_categories=()), max_size=12)
records = st.builds(
    AliasRecord,
    host=st.text(st.characters(exclude_categories=()), min_size=1, max_size=12),
    user=any_text,
    port=st.integers(1, 65535),
)
memories = st.builds(
    AliasMemory,
    st.lists(alias_names, max_size=6).map(tuple),
    st.dictionaries(alias_names, records, max_size=4),
    st.dictionaries(alias_names, st.lists(alias_names, max_size=4).map(tuple)),
)
# platform.node() may hold any character, a lone surrogate included.
computers = any_text


@given(any_text, st.sampled_from(["machines.toml", "lab.toml", ".toml", "a.b.c"]))
def test_the_state_file_stays_beside_the_machine_file(
    computer: str, machine_name: str
) -> None:
    for machine in (
        PurePosixPath("/work/sync") / machine_name,
        PureWindowsPath("C:/work/sync") / machine_name,
    ):
        path = state_path(machine, computer)
        stem = machine.stem
        assert path.parent == machine.parent
        assert path.name.startswith(f"{stem}.state.")
        assert path.name.endswith(".json")
        middle = path.name[len(f"{stem}.state.") : -len(".json")]
        assert middle
        assert all(c.isascii() and (c.isalnum() or c in "._-") for c in middle)
        assert path.name not in {machine.name, machine.name + ".bak"}


@given(memories, computers)
def test_the_state_text_parses_back_to_the_same_memory(
    memory: AliasMemory, computer: str
) -> None:
    memory = _valid(memory)
    text = format_state(memory, computer)

    assert parse_state(text, computer) == memory
    # Always ASCII, so save_state's UTF-8 encoding can never raise.
    assert text.isascii()
    # A fixed point: saving what was read writes the same text.
    assert format_state(parse_state(text, computer), computer) == text


@given(memories, computers)
def test_the_state_file_round_trips_and_leaves_no_other_file(
    memory: AliasMemory, computer: str
) -> None:
    memory = _valid(memory)
    with tempfile.TemporaryDirectory() as folder:
        path = state_path(Path(folder) / "machines.toml", computer)
        save_state(path, format_state(AliasMemory(), computer))
        save_state(path, format_state(memory, computer))

        assert load_state(path, computer) == memory
        assert [item.name for item in Path(folder).iterdir()] == [path.name]


@given(memories, computers, computers)
def test_a_state_written_for_another_computer_is_no_state(
    memory: AliasMemory, writer: str, reader: str
) -> None:
    text = format_state(_valid(memory), writer)

    assert (parse_state(text, reader) is None) == (writer != reader)


def _json_values():
    return st.recursive(
        st.none() | st.booleans() | st.integers() | st.floats() | any_text,
        lambda inner: (
            st.lists(inner, max_size=3)
            | st.dictionaries(any_text | alias_names, inner, max_size=3)
        ),
        max_leaves=8,
    )


@st.composite
def state_like_texts(draw) -> str:
    """Valid states, some with one value replaced or removed, and arbitrary text."""
    computer = draw(st.sampled_from(["workstation", "laptop"]))
    data = json.loads(format_state(_valid(draw(memories)), "workstation"))
    data["computer"] = computer
    paths = [(key,) for key in data]
    paths += [("aliases", alias) for alias in data["aliases"]]
    paths += [
        ("aliases", alias, field)
        for alias in data["aliases"]
        for field in ("host", "port", "user", "extra")
    ]
    paths += [("baselines", alias) for alias in data["baselines"]]
    path = draw(st.sampled_from(paths))
    target = data
    for key in path[:-1]:
        target = target[key]
    choice = draw(st.integers(0, 3))
    if choice == 0:
        target[path[-1]] = draw(_json_values())
    elif choice == 1 and isinstance(target, dict):
        target.pop(path[-1], None)
    text = json.dumps(data, indent=draw(st.sampled_from([None, 1])))
    return draw(st.sampled_from([text, text[: len(text) // 2]]) | any_text)


@given(state_like_texts())
def test_any_text_parses_to_no_state_or_to_names_that_are_never_options(
    text: str,
) -> None:
    memory = parse_state(text, "workstation")

    if memory is not None:
        names = [
            *memory.host_names,
            *memory.records,
            *memory.baselines,
            *(name for before in memory.baselines.values() for name in before),
        ]
        assert all(is_valid_ssh_alias(name) for name in names)
        assert not any(name.startswith("-") for name in names)
        assert all(
            record.host and 1 <= record.port <= 65535
            for record in memory.records.values()
        )


@given(
    st.binary(max_size=64)
    | state_like_texts().map(lambda t: t.encode("utf-8", "surrogatepass"))
)
def test_load_state_never_raises(data: bytes) -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "machines.state.workstation.json"
        path.write_bytes(data)
        memory = load_state(path, "workstation")

    assert memory is None or isinstance(memory, AliasMemory)


def _valid(memory: AliasMemory) -> AliasMemory:
    """A memory the app can hold: tuples for names, as parse_state builds."""
    return AliasMemory(
        tuple(memory.host_names), dict(memory.records), dict(memory.baselines)
    )


# The rename review against its documented rule (docs/architecture.md, Rename
# detection), written independently of the code.
RECORD = AliasRecord("192.0.2.10", "dev", 22)
OTHER = AliasRecord("192.0.2.20", "ops", 2222)
TARGETS = st.sampled_from(
    [
        None,
        AliasTarget("192.0.2.10", 22, proxied=False, user="dev"),
        AliasTarget("192.0.2.10", 22, proxied=True, user="dev"),
        AliasTarget("192.0.2.20", 2222, proxied=False, user="ops"),
        AliasTarget("192.0.2.10", 22, proxied=False, user="root"),
        AliasTarget("192.0.2.10", 2200, proxied=False, user="dev"),
        AliasTarget("192.0.2.30", 22, proxied=False, user="dev"),
    ]
)
review_memories = st.none() | st.builds(
    AliasMemory,
    st.lists(st.sampled_from(POOL), unique=True, max_size=2).map(tuple),
    st.dictionaries(
        st.sampled_from(POOL), st.sampled_from([RECORD, OTHER]), min_size=1
    ),
    st.dictionaries(
        st.sampled_from(POOL),
        st.lists(st.sampled_from(POOL), unique=True, max_size=2).map(tuple),
    ),
)
# Few Host names now, so recorded aliases go missing and new names compete.
review_aliases = st.lists(st.sampled_from(POOL), min_size=1)
review_names = st.lists(st.sampled_from(POOL), unique=True, max_size=3)


def documented_review(memory, aliases, names, targets):
    used = list(dict.fromkeys(aliases))
    if memory is None:
        return {}, set(), AliasMemory(tuple(names), {}, {})
    kept = {a: r for a, r in memory.records.items() if a in used}
    baselines = {a: b for a, b in memory.baselines.items() if a in used}
    missing = [a for a in used if a not in names and a in kept]
    for alias in used:
        if alias in names:
            baselines.pop(alias, None)
        elif alias in missing:
            baselines.setdefault(alias, memory.host_names)

    def matches(name, record):
        target = targets.get(name)
        return target is not None and (target.host, target.user, target.port) == (
            record.host,
            record.user,
            record.port,
        )

    asked = {n for a in missing for n in names if n not in baselines[a]}
    single = {}
    for alias in missing:
        found = [
            n for n in names if n not in baselines[alias] and matches(n, kept[alias])
        ]
        single[alias] = found[0] if len(found) == 1 else None
    taken = Counter(n for n in single.values() if n is not None)
    offers = {
        a: n if n is not None and taken[n] == 1 else None for a, n in single.items()
    }
    return offers, asked, AliasMemory(tuple(names), kept, baselines)


@given(
    review_memories,
    review_aliases,
    review_names,
    st.fixed_dictionaries({name: TARGETS for name in POOL}),
)
def test_review_follows_the_documented_rule(memory, aliases, names, targets) -> None:
    before = copy.deepcopy(memory)
    calls: list[str] = []

    def resolve(name: str) -> AliasTarget | None:
        calls.append(name)
        return targets[name]

    result = review(memory, aliases, names, resolve)
    offers, asked, kept = documented_review(memory, aliases, names, targets)

    assert result.missing == offers
    assert result.memory == kept
    # ssh -G runs once per name that could replace a missing alias, never for
    # a name from the state file alone.
    assert sorted(calls) == sorted(asked)
    assert set(calls) <= set(names)
    assert result.resolved == {name: targets[name] for name in asked}
    # Every offer is a name listed now, absent from the alias's baseline,
    # offered to no other alias.
    for alias, name in result.missing.items():
        if name is not None:
            assert name in names and name not in result.memory.baselines[alias]
    offered = [n for n in result.missing.values() if n is not None]
    assert len(offered) == len(set(offered))
    # The review never changes the memory it was given.
    assert memory == before
    # Reviewing again with what it returned changes nothing.
    again = review(result.memory, aliases, names, resolve)
    assert (again.missing, again.memory, again.resolved) == (
        result.missing,
        result.memory,
        result.resolved,
    )


@given(
    review_memories,
    review_aliases,
    review_names,
    st.integers(0, 4),
)
def test_a_review_that_fails_changes_nothing(memory, aliases, names, fail_at) -> None:
    before = copy.deepcopy(memory)
    calls: list[str] = []

    def resolve(name: str) -> AliasTarget | None:
        calls.append(name)
        if len(calls) > fail_at:
            raise RuntimeError("fictional ssh -G failure")
        return AliasTarget("192.0.2.10", 22, proxied=False, user="dev")

    try:
        review(memory, aliases, names, resolve)
    except RuntimeError:
        pass
    assert memory == before


# A failed startup review in the app: fictional SSH folder, fake checker.
OLD = Machine("garden", "Garden", alias="old-host")
SPARE = Machine("spare", "Spare", alias="spare-host")
LAB = Machine("lab", "Lab", addresses=("192.0.2.50",))
SAME = AliasTarget("192.0.2.10", 22, proxied=False, user="dev")


class FakeChecker:
    def __init__(self, targets: dict[str, AliasTarget | None]) -> None:
        self.targets = targets
        self.resolved: list[str] = []

    def resolve_alias(self, alias: str) -> AliasTarget | None:
        self.resolved.append(alias)
        return self.targets.get(alias)

    def port_open(self, host: str, port: int) -> bool:
        return host == "192.0.2.10"


def broken_host_names(folder: Path, skip: Path | None = None) -> list[str]:
    raise RuntimeError("fictional failure")


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_external_actions", "no_app_connections")
async def test_a_failed_startup_review_leaves_the_state_file_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ssh"
    folder.mkdir()
    (folder / "config").write_text("Host spare-host\n", encoding="utf-8")
    monkeypatch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder))
    monkeypatch.setattr(app_module, "host_names", broken_host_names)
    machines = (OLD, SPARE, LAB)
    path = tmp_path / "machines.toml"
    text = format_machines(machines)
    path.write_text(text, encoding="utf-8")
    # old-host was missing at the last run; spare-host was listed.
    memory = AliasMemory(
        ("spare-host", "hop-host"),
        {"old-host": RECORD, "spare-host": RECORD},
        {"old-host": ("old-host", "hop-host")},
    )
    state = state_path(path, platform.node())
    state.write_text(format_state(memory, platform.node()), encoding="utf-8")
    saved = state.read_bytes()
    checker = FakeChecker({"old-host": SAME, "spare-host": SAME})
    app = SSHWorkbenchApp(machines, config_path=path, file_text=text, checker=checker)

    async with app.run_test() as pilot:

        def states() -> list[State]:
            return [widget.state for widget in app.query(StatusSymbol)]

        await wait_for(pilot, lambda: states() and State.CHECKING not in states())
        assert states() == [State.NOT_FOUND, State.ONLINE, State.OFFLINE]
        assert checker.resolved == ["spare-host"]
        assert not app._resolving

    assert state.read_bytes() == saved
    assert sorted(item.name for item in tmp_path.iterdir()) == sorted(
        ["machines.toml", "ssh", state.name]
    )
