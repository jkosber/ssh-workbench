"""Property: over any run of reviews, a vanished alias is offered the one name
added since it was last listed that resolves to its record.

Fix 044cd86 (offers): a review compared only with the names of the review
before it, so a name that was ambiguous or unresolved when it first appeared
was never offered later, and an offer was kept after a second match appeared.
"""

from collections import Counter

from hypothesis import given, settings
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
def runs(draw: st.DrawFn):
    aliases = draw(st.lists(st.sampled_from(ALIASES), min_size=1, unique=True))
    records = {alias: draw(st.sampled_from(RECORDS)) for alias in aliases}
    before = draw(st.lists(st.sampled_from(OTHERS), unique=True))
    rounds = draw(
        st.lists(
            st.lists(st.sampled_from(NAMES), unique=True).flatmap(
                lambda names: st.tuples(
                    st.just(names),
                    st.fixed_dictionaries(
                        {name: st.sampled_from(TARGETS) for name in names}
                    ),
                )
            ),
            min_size=1,
            max_size=5,
        )
    )
    return aliases, records, tuple(aliases) + tuple(before), rounds


# Up to five reviews per example; fifty runs keep the suite within budget.
@settings(max_examples=50)
@given(runs())
def test_offers_follow_the_names_added_since_an_alias_was_listed(run) -> None:
    aliases, records, previous, rounds = run
    state = AliasMemory(previous, dict(records), {})
    last_listed = {alias: previous for alias in aliases}

    for names, targets in rounds:
        result = review(state, aliases, names, targets.get)

        assert result.missing == expected_offers(records, names, targets, last_listed)
        for alias in aliases:
            if alias in names:
                last_listed[alias] = tuple(names)
        state = result.memory
