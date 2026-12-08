"""Properties: a machine file beyond the TOML parser's limits fails as a TOML error.

Python's tomllib raises RecursionError for nesting past the recursion limit
(Hypothesis raises that limit by about 2000 while a test runs, hence the deep
nesting range below) and for a dotted key of more than 1000 parts, and
ValueError for a decimal integer past the 4300-digit conversion limit. Whatever
the construct, its depth or length and where it sits in the file, the loader
reports one fixed ConfigError that quotes nothing from the document. Fictional
text only.
"""

import tomllib
import traceback

from hypothesis import event, given
from hypothesis import strategies as st

from ssh_workbench.config import ConfigError, Machine, format_machines, parse_machines

MESSAGE = "TOML: could not parse the file"
MACHINES = (Machine("studio", "Studio", addresses=("192.0.2.40",)),)
KEYS = st.sampled_from(
    ["private-marker", "secret_key", "hidden-word", "garden42", "Studio_Box"]
)


@st.composite
def nested_value(draw, depth: st.SearchStrategy[int]) -> str:
    """Arrays and inline tables nested in a repeating order, n levels deep."""
    levels = draw(depth)
    key = draw(KEYS)
    pattern = draw(st.lists(st.booleans(), min_size=1, max_size=6))
    kinds = [pattern[level % len(pattern)] for level in range(levels)]
    opening = "".join("[" if is_array else f"{{{key} = " for is_array in kinds)
    closing = "".join("]" if is_array else "}" for is_array in reversed(kinds))
    inner = draw(st.sampled_from(["1", "[]", "{}", '"x"']))
    return opening + inner + closing


@st.composite
def dotted_key(draw, parts: st.SearchStrategy[int]) -> str:
    count = draw(parts)
    key = draw(KEYS)
    quoted = draw(st.booleans())
    part = f'"{key}"' if quoted else key
    return ".".join([part] * count)


@st.composite
def decimal_integer(draw, digits: st.SearchStrategy[int]) -> str:
    count = draw(digits)
    body = draw(st.sampled_from("123456789")) + "7" * (count - 1)
    if draw(st.booleans()):
        body = "_".join(body)
    return draw(st.sampled_from(["", "+", "-"])) + body


@st.composite
def document(
    draw,
    nesting: st.SearchStrategy[int],
    parts: st.SearchStrategy[int],
    digits: st.SearchStrategy[int],
) -> tuple[str, str, str]:
    """A schema 2 machine file holding one construct, its key and its kind."""
    key = draw(KEYS)
    kind = draw(st.sampled_from(["nesting", "dotted", "header", "inline", "integer"]))
    if kind == "nesting":
        line = f"{key} = {draw(nested_value(nesting))}"
    elif kind == "dotted":
        line = f"{draw(dotted_key(parts))} = 1"
    elif kind == "inline":
        line = f"{key} = {{{draw(dotted_key(parts))} = 1}}"
    elif kind == "header":
        brackets = draw(st.sampled_from([("[", "]"), ("[[", "]]")]))
        line = f"{brackets[0]}{draw(dotted_key(parts))}{brackets[1]}"
    else:
        integer = draw(decimal_integer(digits))
        line = draw(
            st.sampled_from(
                [f"{key} = {integer}", f"{key} = [{integer}]", f"port = {integer}"]
            )
        )
    head = f"# {key}\nschema_version = 2\n"
    machine = '[[machines]]\nid = "lab"\nname = "Lab"\naddresses = ["192.0.2.50"]\n'
    where = draw(st.sampled_from(["top", "in-machine", "after-machine"]))
    if where == "top" or line.startswith("["):
        text = head + line + "\n" + machine
    elif where == "in-machine":
        text = head + machine + line + "\n"
    else:
        text = head + machine + "[machines.extra]\n" + line + "\n"
    return text, key, kind


def outcome(text: str) -> ConfigError | None:
    try:
        parse_machines(text)
    except Exception as caught:  # noqa: BLE001 - the property checks the type
        error = caught
    else:
        return None
    # Asserted outside the handler, so the parser's own exception, whose line
    # varies with the stack, is not chained to the failure Hypothesis replays.
    assert type(error) is ConfigError, f"{type(error).__name__} escaped the loader"
    return error


def toml_limit_hit(text: str) -> bool:
    """Whether tomllib itself fails for a limit rather than for syntax."""
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    except RecursionError, ValueError:
        return True
    return False


@given(
    document(
        nesting=st.integers(2500, 10000),
        parts=st.integers(1001, 10000),
        digits=st.integers(4301, 6000),
    )
)
def test_any_construct_beyond_the_limits_gives_the_fixed_toml_error(
    case: tuple[str, str, str],
) -> None:
    text, key, kind = case
    event(kind)

    error = outcome(text)

    assert error is not None
    assert str(error) == MESSAGE
    report = "".join(traceback.format_exception(error))
    assert key not in report
    # Nothing of the parser's own failure is chained into the report.
    assert "RecursionError" not in report
    assert "Exceeds the limit" not in report
    # The parser still works after the failure.
    assert parse_machines(format_machines(MACHINES)) == list(MACHINES)


@given(
    document(
        nesting=st.integers(1, 10000),
        parts=st.integers(1, 10000),
        digits=st.integers(1, 6000),
    )
)
def test_at_any_size_the_loader_raises_only_config_errors(
    case: tuple[str, str, str],
) -> None:
    text, key, kind = case
    event(kind)

    error = outcome(text)

    # Each construct adds a key the schema does not know, so nothing loads.
    assert error is not None
    if toml_limit_hit(text):
        assert str(error) == MESSAGE
    assert key not in str(error)
