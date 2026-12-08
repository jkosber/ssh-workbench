"""Implicit invariants of forms.py: what the machine form can produce, how its
fields agree with the loader's rules, where its problems are shown, and how the
form and the key picker behave on screen. Fictional values only.

Most properties call MachineForm._check on FormValues, which stands in for the
widgets the form reads; test_the_real_form_reads_and_refills_like_the_model
checks that the real form gives the same answer for the same values.
"""

import asyncio
import re
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support import wait_for
from textual.app import App
from textual.document._document import Document
from textual.widgets import Checkbox, Input, RadioButton, TextArea

from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    is_valid_address,
    is_valid_key_path,
    parse_machines,
)
from ssh_workbench.forms import FIELDS, MachineForm

# Every field the form reads from an Input.
INPUTS = ("id", "name", "alias", "addresses", "user", "port", "key")
DIRECT = {"id": "box", "name": "Box", "addresses": "box.example"}
ALIAS = {"id": "box", "name": "Box", "alias": "box-host"}


class Value:
    def __init__(self, value: object) -> None:
        self.value = value


class Text:
    """The text a TextArea holds after it is given `text`."""

    def __init__(self, text: str) -> None:
        self.text = Document(text).text


class FormValues:
    """The values MachineForm._check reads, without a screen."""

    def __init__(
        self,
        values: dict[str, str],
        direct: bool,
        export: bool = False,
        links: str = "",
        ids: frozenset[str] = frozenset(),
        hosts: tuple[str, ...] = (),
    ) -> None:
        self.widgets: dict[str, Any] = {
            f"#form-{field}": Value(values.get(field, "")) for field in INPUTS
        }
        self.widgets["#form-export_alias"] = Value(export)
        self.widgets["#form-links"] = Text(links)
        self.direct = direct
        self.ids = ids
        self.host_names = hosts

    def ids_in_use(self) -> frozenset[str]:
        return self.ids

    def query_one(self, selector: str, kind: object = None) -> Any:
        return self.widgets[selector]

    def _direct(self) -> bool:
        return self.direct

    def _table(self) -> tuple[dict[str, object], list[int]]:
        return MachineForm._table(self)

    def check(self) -> tuple[Machine | None, str | None, str]:
        return MachineForm._check(self)


# Strategies -----------------------------------------------------------------

SPECIALS = ' \t\u00a0\u3000,-._@~/\\%"\u2028:0aA\u0663'
WORDS = st.text(st.sampled_from(SPECIALS) | st.characters(), max_size=8)
IDS = st.from_regex(r"[a-z0-9]{1,5}(?:-[a-z0-9]{1,3}){0,2}", fullmatch=True)
ALIASES = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,8}", fullmatch=True)
USERS = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,8}", fullmatch=True)
LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,5}[A-Za-z0-9])?"
HOSTS = st.from_regex(rf"{LABEL}(?:\.{LABEL}){{0,2}}", fullmatch=True).filter(
    is_valid_address
)
ADDRESSES = st.one_of(st.ip_addresses().map(str), HOSTS)
KEYS = st.one_of(
    st.lists(
        st.from_regex(r"[A-Za-z0-9_. -]{1,6}", fullmatch=True), min_size=1, max_size=3
    ).map(lambda parts: "~/" + "/".join(parts)),
    st.sampled_from(
        ["/home/example/.ssh/id_ed25519", "C:\\Users\\example\\.ssh\\id_ed25519"]
    ),
).filter(is_valid_key_path)
URLS = st.builds(
    lambda scheme, host, path: f"{scheme}://{host}/{path}",
    st.sampled_from(["http", "https"]),
    HOSTS,
    st.from_regex(r"[a-z0-9/._-]{0,8}", fullmatch=True),
)
NAMES = st.text(min_size=1, max_size=10).filter(str.strip)


def plain(name: str) -> bool:
    """A link name the form's one-line-per-link box can hold as written."""
    return name == name.strip() and name.splitlines() == [name]


def machines(names: st.SearchStrategy[str] = NAMES) -> st.SearchStrategy[Machine]:
    links = st.lists(
        st.builds(Link, names, URLS), max_size=3, unique_by=lambda link: link.name
    ).map(tuple)
    alias = st.builds(Machine, IDS, NAMES, alias=ALIASES, links=links)
    direct = st.builds(
        Machine,
        IDS,
        NAMES,
        user=st.none() | USERS,
        addresses=st.lists(ADDRESSES, min_size=1, max_size=3, unique=True).map(tuple),
        port=st.none() | st.integers(1, 65535),
        key=st.none() | KEYS,
        links=links,
        export_alias=st.booleans(),
    )
    return st.one_of(alias, direct)


def text_of(machine: Machine | None) -> dict[str, str]:
    """Form values that describe `machine`, one of several ways to type them."""
    if machine is None:
        return {}
    return {
        "id": machine.id,
        "name": machine.name,
        "alias": machine.alias or "",
        "addresses": " , ".join(machine.addresses),
        "user": machine.user or "",
        "port": "" if machine.port is None else f" {machine.port}",
        "key": machine.key or "",
    }


@st.composite
def form_values(draw: st.DrawFn) -> FormValues:
    """A form state: mostly a valid machine's values with up to two fields
    replaced, its ID sometimes in use or among the Host names."""
    machine = None if draw(st.integers(0, 9)) == 9 else draw(machines())
    values = text_of(machine)
    for field in draw(st.sets(st.sampled_from(INPUTS), max_size=2)):
        values[field] = draw(WORDS)
    direct = draw(st.booleans()) if machine is None else machine.alias is None
    links = "\n".join(
        f"{link.name} {link.url}" for link in getattr(machine, "links", ())
    )
    if draw(st.integers(0, 3)) == 3:
        links = draw(st.text(max_size=30))
    ids = frozenset(draw(st.sets(st.sampled_from(["garden", "lab", "studio-2"]))))
    hosts = tuple(draw(st.sets(st.sampled_from(["garden", "Lab-host", "web.1"]))))
    if machine is not None:
        if draw(st.integers(0, 4)) == 4:
            ids |= {machine.id}
        if draw(st.integers(0, 2)) == 2:
            hosts += (machine.id,)
    export = draw(st.booleans())
    return FormValues(values, direct, export, links, ids, hosts)


def others(ids: frozenset[str]) -> list[Machine]:
    return [Machine(identifier, "Other", alias="other-host") for identifier in ids]


# Pure properties -------------------------------------------------------------


@given(form_values())
def test_what_a_submitted_form_can_produce(form: FormValues) -> None:
    """A machine the form accepts is one the loader reads back, with an unused
    ID, no exported ID among the Host names, and an ID, alias, user and
    addresses SSH cannot read as an option; a refused form names a field and a
    problem."""
    machine, field, problem = form.check()
    if machine is None:
        assert field in FIELDS
        assert problem
        return
    assert (field, problem) == (None, "")
    assert machine.id not in form.ids
    assert not (machine.export_alias and machine.id in form.host_names)
    saved = [*others(form.ids), machine]
    assert parse_machines(format_machines(saved)) == saved
    words = [machine.id, machine.alias, machine.user, *machine.addresses]
    for word in filter(None, words):
        assert not word.startswith("-")
        assert re.search(r"[\s@%\"]", word) is None
    if machine.key is not None:
        assert machine.key == machine.key.strip()
        assert not machine.key.lower().endswith(".pub")
    assert machine.port is None or 1 <= machine.port <= 65535


def loads(field: str, saved: object) -> bool:
    """Whether the loader reads a file whose machine has `saved` in `field`,
    the other fields being those of the valid machine of the field's kind."""
    base = ALIAS if field in ("id", "name", "alias") else DIRECT
    values: dict[str, Any] = {
        "id": base["id"],
        "name": base["name"],
        **({"alias": base["alias"]} if "alias" in base else {}),
        **({"addresses": (base["addresses"],)} if "addresses" in base else {}),
    }
    values[field] = saved
    try:
        parse_machines(format_machines([Machine(**values)]))
    except ConfigError:
        return False
    return True


def expected(field: str, value: str) -> tuple[bool, object]:
    """Whether the loader accepts `value` typed into `field`, and what it saves:
    the form's reading of the text (strip, split addresses), then the file's
    rules applied by writing that value to a file and reading it back."""
    stripped = value.strip()
    if field == "name":
        return loads(field, value), value
    if field in ("id", "alias"):
        return loads(field, stripped), stripped
    if field == "addresses":
        words = tuple(value.replace(",", " ").split())
        return loads(field, words), words
    if field in ("user", "key"):
        return not stripped or loads(field, stripped), stripped or None
    assert field == "port"
    if not stripped:
        return True, None
    digits = stripped.isascii() and stripped.isdigit() and len(stripped) <= 5
    return digits and 1 <= int(stripped) <= 65535, int(stripped) if digits else None


def check_field(field: str, value: str) -> None:
    base = ALIAS if field in ("id", "name", "alias") else DIRECT
    machine, place, _ = FormValues(base | {field: value}, base is DIRECT).check()
    accepted, saved = expected(field, value)
    assert (machine is not None) == accepted
    if machine is None:
        assert place == field
    else:
        assert getattr(machine, field) == saved


@given(st.sampled_from(INPUTS), WORDS | ADDRESSES | USERS | KEYS)
def test_each_field_follows_the_loader_rule(field: str, value: str) -> None:
    check_field(field, value)


def test_every_short_port_entry_follows_the_port_rule() -> None:
    # Every ASCII digit string of one to three digits, and wider edges;
    # scripts/proofs/forms.py checks every one of one to five digits.
    for width in range(1, 4):
        for number in range(10**width):
            check_field("port", f"{number:0{width}d}")
    for number in (*range(65530, 65540), 1000, 9999, 10000, 99999, 0):
        check_field("port", f"{number:05d}")
        check_field("port", f" {number}\t")


@st.composite
def link_boxes(draw: st.DrawFn) -> tuple[str, int]:
    """Link lines with blank lines between them and one bad line; the bad
    line's one-based number."""
    count = draw(st.integers(0, 3))
    names = draw(
        st.lists(
            st.from_regex(r"[A-Za-z]{1,6}", fullmatch=True),
            min_size=count + 1,
            max_size=count + 1,
            unique=True,
        )
    )
    lines = [f"{name} https://{name.lower()}.example" for name in names[:count]]
    bad = draw(
        st.sampled_from(
            ["{} ", "{} http://", "{} ftp://x.example", "{} https://u@x.example"]
        )
    )
    lines.append(bad.format(names[count]))
    for _ in range(draw(st.integers(0, 4))):
        lines.insert(
            draw(st.integers(0, len(lines))), draw(st.sampled_from(["", " ", "\t"]))
        )
    lines += draw(
        st.lists(st.sampled_from(["", "Tail https://tail.example"]), max_size=2)
    )
    return "\n".join(lines), lines.index(bad.format(names[count])) + 1


@given(link_boxes())
def test_a_link_problem_names_the_line_it_is_on(box: tuple[str, int]) -> None:
    text, number = box
    _, field, problem = FormValues(ALIAS, False, links=text).check()
    assert field == "links"
    assert problem.startswith(f"Line {number}")


# On screen -------------------------------------------------------------------


class Host(App[None]):
    pass


def on_loop(
    loop: asyncio.AbstractEventLoop,
) -> Callable[[Coroutine[Any, Any, Any]], Any]:
    """Run a coroutine on the app's loop from the thread Hypothesis runs in."""

    def run(coroutine: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, loop).result(timeout=30)

    return run


def new_form(
    machine: Machine | None = None,
    save: Callable[[Machine], str | None] = lambda machine: None,
    warning: str | None = None,
) -> MachineForm:
    return MachineForm(machine, frozenset, (), save, lambda: warning)


async def push(app: App[None], pilot, screen) -> Any:
    app.push_screen(screen)
    await wait_for(pilot, lambda: app.screen is screen and screen.is_mounted)
    return screen


def fill(form: MachineForm, state: FormValues) -> None:
    for field in INPUTS:
        form.query_one(f"#form-{field}", Input).value = state.widgets[
            f"#form-{field}"
        ].value
    form.query_one("#kind-direct", RadioButton).value = state.direct
    form.query_one("#kind-alias", RadioButton).value = not state.direct
    form.query_one("#form-export_alias", Checkbox).value = state.widgets[
        "#form-export_alias"
    ].value
    form.query_one("#form-links", TextArea).text = state.widgets["#form-links"].text
    form.ids_in_use = lambda: state.ids
    form.host_names = state.host_names


@pytest.mark.asyncio
async def test_the_real_form_reads_and_refills_like_the_model() -> None:
    """Two checks on one screen, so the app starts once: the real form answers
    as FormValues does for the same values, and an unchanged edit keeps the
    machine when its link names are ones the one-line-per-link box can hold
    (test_config_link_name_line_break.py: a name with a line break does not
    load, and the form drops a name's outer spaces)."""
    app = Host()
    async with app.run_test(size=(80, 24)) as pilot:
        form = await push(app, pilot, new_form())
        run = on_loop(asyncio.get_running_loop())

        async def compare(state: FormValues) -> None:
            fill(form, state)
            assert form._check() == state.check()

        async def edit(machine: Machine) -> None:
            form.machine = machine
            await form.recompose()
            assert form._check() == (machine, None, "")

        @settings(max_examples=12)
        @given(form_values())
        def same(state: FormValues) -> None:
            run(compare(state))

        @settings(max_examples=3)
        @given(machines(NAMES.filter(plain)))
        def round_trip(machine: Machine) -> None:
            run(edit(machine))

        await asyncio.to_thread(same)
        form.ids_in_use = frozenset
        form.host_names = ()
        await asyncio.to_thread(round_trip)
