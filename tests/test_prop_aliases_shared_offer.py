"""Property: one review never offers the same new name to two vanished aliases.

Fix 293277d: a new name that resolved to the record of two vanished aliases was
offered to both, so U on either machine claimed the same Host entry.
"""

from collections import Counter

from hypothesis import given
from hypothesis import strategies as st

from ssh_workbench.aliases import AliasMemory, AliasRecord, review
from ssh_workbench.status import AliasTarget

RECORDS = (
    AliasRecord("192.0.2.10", "dev", 22),
    AliasRecord("192.0.2.20", "ops", 2222),
)
# What ssh -G may say for a name: nothing, one of the records, or elsewhere.
TARGETS = (
    None,
    AliasTarget("192.0.2.10", 22, proxied=False, user="dev"),
    AliasTarget("192.0.2.20", 2222, proxied=False, user="ops"),
    AliasTarget("198.51.100.7", 22, proxied=False, user="dev"),
)
ALIASES = ("old-a", "old-b", "old-c")
OTHERS = ("new-a", "new-b", "new-c", "hop-host")
NAMES = ALIASES + OTHERS


def matches(target: AliasTarget | None, record: AliasRecord) -> bool:
    return target is not None and (target.host, target.user, target.port) == (
        record.host,
        record.user,
        record.port,
    )


def expected_offers(
    records: dict[str, AliasRecord],
    names: list[str],
    targets: dict[str, AliasTarget | None],
    last_listed: dict[str, tuple[str, ...]],
) -> dict[str, str | None]:
    """The documented rule: a missing alias is offered the single name, absent
    when the alias was last listed, that resolves to its record, unless another
    missing alias is offered the same name."""
    sole: dict[str, str | None] = {}
    for alias, record in records.items():
        if alias in names:
            continue
        found = [
            name
            for name in names
            if name not in last_listed[alias] and matches(targets.get(name), record)
        ]
        sole[alias] = found[0] if len(found) == 1 else None
    taken = Counter(name for name in sole.values() if name is not None)
    return {
        alias: name if name is not None and taken[name] == 1 else None
        for alias, name in sole.items()
    }


@st.composite
def scenarios(draw: st.DrawFn):
    aliases = draw(st.lists(st.sampled_from(ALIASES), min_size=1, unique=True))
    # Aliases with a record were literal Host names at the last review.
    records = {
        alias: draw(st.sampled_from(RECORDS))
        for alias in aliases
        if draw(st.booleans()) or alias == aliases[0]
    }
    before = draw(st.lists(st.sampled_from(OTHERS), unique=True))
    previous = tuple(aliases) + tuple(before)
    names = draw(st.lists(st.sampled_from(NAMES), unique=True))
    targets = {name: draw(st.sampled_from(TARGETS)) for name in names}
    return aliases, records, previous, names, targets


@given(scenarios())
def test_a_new_name_is_offered_to_at_most_one_vanished_alias(scenario) -> None:
    aliases, records, previous, names, targets = scenario
    state = AliasMemory(previous, dict(records), {})

    result = review(state, aliases, names, targets.get)

    expected = expected_offers(
        records, names, targets, {alias: previous for alias in records}
    )
    assert result.missing == expected
    offered = [name for name in result.missing.values() if name is not None]
    assert len(offered) == len(set(offered))
