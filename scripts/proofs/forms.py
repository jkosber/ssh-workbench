"""Proved and bounded invariants of the machine form and the key picker.

Fictional values only: the screens run headless in a bare Textual app, with no
machine file, SSH config or browser. Run from the repository root:

    uv run --locked --with crosshair-tool --with z3-solver \
        python scripts/proofs/forms.py

Prints one line per invariant (PROVED or BOUNDED, the name and the scope) and
exits 1 if any is refuted.
"""

import asyncio
import itertools
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from textual.app import App
from textual.document._document import Document
from textual.widgets import Checkbox, Input, OptionList, RadioButton, Static, TextArea

from ssh_workbench.config import (
    ConfigError,
    Link,
    Machine,
    format_machines,
    parse_machines,
)
from ssh_workbench.forms import KeyChoice, KeyPlan, KeySetup, MachineForm

INPUTS = ("id", "name", "alias", "addresses", "user", "port", "key")
DIRECT = {"id": "box", "name": "Box", "addresses": "box.example"}
ALIAS = {"id": "box", "name": "Box", "alias": "box-host"}
# Spaces (ASCII, tab, ideographic), separators, option and path characters,
# letters, an ASCII and an Arabic-Indic digit.
ALPHABET = " \t\u3000,-._@~/\\%aA0\u0663:"
LENGTH = 4
REFUTED: list[str] = []


def report(verdict: str, name: str, scope: str, failures: list[str]) -> None:
    if failures:
        REFUTED.append(name)
        print(f"REFUTED {name}: {failures[0]}")
    else:
        print(f"{verdict} {name}: {scope}")


class Value:
    def __init__(self, value: object) -> None:
        self.value = value


class Text:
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
        hosts: tuple[str, ...] = (),
    ) -> None:
        self.widgets: dict[str, Any] = {
            f"#form-{field}": Value(values.get(field, "")) for field in INPUTS
        }
        self.widgets["#form-export_alias"] = Value(export)
        self.widgets["#form-links"] = Text(links)
        self.direct = direct
        self.host_names = hosts

    def ids_in_use(self) -> frozenset[str]:
        return frozenset({"other"})

    def query_one(self, selector: str, kind: object = None) -> Any:
        return self.widgets[selector]

    def _direct(self) -> bool:
        return self.direct

    def _table(self) -> tuple[dict[str, object], list[int]]:
        return MachineForm._table(self)

    def check(self) -> tuple[Machine | None, str | None, str]:
        return MachineForm._check(self)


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
    the form's reading of the text, then the file's rules applied by writing
    that value to a file and reading it back. "other" is the ID in use."""
    stripped = value.strip()
    if field == "id":
        return loads(field, stripped) and stripped != "other", stripped
    if field == "name":
        return loads(field, value), value
    if field == "alias":
        return loads(field, stripped), stripped
    if field == "addresses":
        words = tuple(value.replace(",", " ").split())
        return loads(field, words), words
    if field in ("user", "key"):
        return not stripped or loads(field, stripped), stripped or None
    if not stripped:
        return True, None
    digits = stripped.isascii() and stripped.isdigit() and len(stripped) <= 5
    return digits and 1 <= int(stripped) <= 65535, int(stripped) if digits else None


def typed(field: str, value: str) -> FormValues:
    base = ALIAS if field in ("id", "name", "alias") else DIRECT
    return FormValues(base | {field: value}, base is DIRECT)


def words(alphabet: str, length: int) -> Iterator[str]:
    for size in range(length + 1):
        for letters in itertools.product(alphabet, repeat=size):
            yield "".join(letters)


def port_entry() -> None:
    failures = []
    for width in range(1, 6):
        for number in range(10**width):
            text = f"{number:0{width}d}"
            machine, field, _ = typed("port", text).check()
            good = 1 <= number <= 65535
            if (machine is not None) != good or (
                machine is not None and machine.port != number
            ):
                failures.append(f"port {text!r} gives {machine}, {field}")
            elif machine is None and field != "port":
                failures.append(f"port {text!r} reported on {field}")
    report(
        "PROVED",
        "port-entry",
        "every ASCII digit string of 1 to 5 digits (111110): saved as int(s) "
        "exactly when 1 <= int(s) <= 65535, else refused on the port field",
        failures,
    )


def field_rules() -> None:
    agreement: list[str] = []
    loadable: list[str] = []
    options: list[str] = []
    count = 0
    for field in INPUTS:
        for value in words(ALPHABET, LENGTH):
            count += 1
            machine, place, _ = typed(field, value).check()
            accepted, saved = expected(field, value)
            if (machine is not None) != accepted or (
                machine is None and place != field
            ):
                agreement.append(f"{field}={value!r}: {machine}, {place}")
                continue
            if machine is None:
                continue
            if getattr(machine, field) != saved:
                agreement.append(f"{field}={value!r} saved {machine}")
            records = [Machine("other", "Other", alias="other-host"), machine]
            if parse_machines(format_machines(records)) != records:
                loadable.append(f"{field}={value!r}")
            for word in filter(None, (machine.alias, machine.user, *machine.addresses)):
                if word.startswith("-") or any(c.isspace() for c in word):
                    options.append(f"{field}={value!r} gives {word!r}")
            if machine.key is not None and machine.key != machine.key.strip():
                options.append(f"{field}={value!r} gives key {machine.key!r}")
    scope = (
        f"every string up to length {LENGTH} over {ALPHABET!r} in each of the "
        f"7 inputs ({count} forms), other fields valid"
    )
    report("BOUNDED", "field-rule-agreement", scope, agreement)
    report("BOUNDED", "form-output-loads-back", scope, loadable)
    report(
        "BOUNDED",
        "no-option-like-value",
        f"ID, alias, user and addresses start with no - and hold no space; a key "
        f"has no outer space; {scope}",
        options,
    )


def port_saved(port: str) -> object:
    """CrossHair target: what the form saves for a typed port.

    post: __return__ == (int(port.strip()) if (port.strip().isascii() and port.strip().isdigit() and len(port.strip()) <= 5 and 1 <= int(port.strip()) <= 65535) else ("none" if not port.strip() else "refused"))
    """  # noqa: E501
    machine, _, _ = typed("port", port).check()
    if machine is None:
        return "refused"
    return "none" if machine.port is None else machine.port


def crosshair_port(seconds: int) -> None:
    target = f"{Path(__file__).resolve()}:{port_saved.__code__.co_firstlineno}"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "crosshair",
            "check",
            "--report_all",
            f"--per_condition_timeout={seconds}",
            target,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = (result.stdout + result.stderr).strip().splitlines()
    failures = [line for line in lines if ": error:" in line]
    if result.returncode not in (0, 1) and not failures:
        failures = [f"crosshair exited {result.returncode}: {lines[-1:]}"]
    verdict = (
        "PROVED" if any("Confirmed over all paths" in x for x in lines) else ("BOUNDED")
    )
    report(
        verdict,
        "port-entry-any-string",
        f"CrossHair over every str port, {seconds} CPU s: "
        + ("confirmed over all paths" if verdict == "PROVED" else "no counterexample"),
        failures,
    )


# On screen ---------------------------------------------------------------------


class Host(App[None]):
    pass


async def wait_for(pilot, predicate: Callable[[], bool]) -> None:
    # Generous: the screens mount slowly on a busy machine.
    async with asyncio.timeout(20):
        while not predicate():
            await pilot.pause()


async def push(app: App[None], pilot, screen, callback=None) -> Any:
    app.push_screen(screen, callback)
    await wait_for(pilot, lambda: app.screen is screen and screen.is_mounted)
    return screen


def new_form(machine=None, save=lambda machine: None, warning=None, hosts=()):
    return MachineForm(machine, frozenset, hosts, save, lambda: warning)


def fill(form: MachineForm, values: dict[str, str], direct: bool, export=False):
    """Type `values` and choose the kind. Only the chosen ring is set: setting
    both lets the RadioSet turn the old one back on (see kind_settled)."""
    for field in INPUTS:
        form.query_one(f"#form-{field}", Input).value = values.get(field, "")
    form.query_one(
        "#kind-direct" if direct else "#kind-alias", RadioButton
    ).value = True
    form.query_one("#form-export_alias", Checkbox).value = export
    form.query_one("#form-links", TextArea).text = ""


def kind_settled(form: MachineForm, direct: bool) -> bool:
    other = form.query_one("#kind-alias" if direct else "#kind-direct", RadioButton)
    return form._direct() == direct and not other.value


def answers(keys, valid, warning, refused) -> tuple[int, bool]:
    saves, armed, closed = 0, False, False
    for key in keys:
        if closed:
            break
        if key == "escape":
            closed = True
        elif valid and warning and not armed:
            armed = True
        elif valid:
            saves += 1
            closed, armed = not refused, False
    return saves, closed


async def answers_once(app, pilot) -> None:
    failures = []
    sequences = [
        keys
        for size in range(1, 5)
        for keys in itertools.product(("ctrl+s", "escape"), repeat=size)
    ]
    for keys in sequences:
        for valid, warning, refused in itertools.product((False, True), repeat=3):
            saved: list[Machine] = []
            closed: list[object] = []

            def save(machine: Machine, refused=refused) -> str | None:
                saved.append(machine)
                return "Fictional save problem." if refused else None

            form = new_form(save=save, warning="W" if warning else None)
            await push(app, pilot, form, closed.append)
            if valid:
                fill(form, ALIAS, False)
            await pilot.press(*keys)
            await pilot.pause()
            want = answers(keys, valid, warning, refused)
            if (len(saved), bool(closed)) != want or len(closed) > 1:
                failures.append(f"{keys} {valid=} {warning=} {refused=}: {saved}")
            if app.screen is form:
                app.pop_screen()
                await wait_for(pilot, lambda form=form: app.screen is not form)
    report(
        "BOUNDED",
        "form-answers-once",
        f"every Ctrl+S/Escape sequence of 1 to 4 keys ({len(sequences)}) x valid "
        "or not x rewrite warning or not x save refused or not: saves and closes "
        "match the rules, at most one close",
        failures,
    )


# One invalid value per field, on top of a valid machine of the field's kind.
FAILING: dict[str, tuple[bool, dict[str, str]]] = {
    "id": (False, {"id": "Bad id"}),
    "name": (False, {"name": " "}),
    "alias": (False, {"alias": "-bad"}),
    "addresses": (True, {"addresses": "-bad"}),
    "user": (True, {"user": "a b"}),
    "port": (True, {"port": "0"}),
    "key": (True, {"key": "relative"}),
    "export_alias": (True, {}),
    "links": (False, {}),
}
WIDTHS = (40, 44, 50, 59, 60, 70, 79, 80, 100, 120)
HEIGHTS = (16, 17, 18, 20, 24, 30)


async def focus_after_failed_save(app, pilot) -> None:
    failures = []
    form = await push(app, pilot, new_form(hosts=("box",)))
    for width, height in itertools.product(WIDTHS, HEIGHTS):
        await pilot.resize_terminal(width, height)
        await pilot.pause()
        for field, (direct, values) in FAILING.items():
            base = DIRECT if direct else ALIAS
            fill(form, base | values, direct, export=field == "export_alias")
            if field == "links":
                form.query_one("#form-links", TextArea).text = "Docs"
            await wait_for(pilot, lambda direct=direct: kind_settled(form, direct))
            start = (
                "#form-id"
                if field in ("key", "export_alias", "links")
                else ("#form-links")
            )
            form.query_one(start).focus()
            await pilot.pause()
            await pilot.pause()
            await pilot.press("ctrl+s")
            target = form.query_one(f"#form-{field}")
            try:
                await wait_for(pilot, lambda target=target: app.focused is target)
            except TimeoutError:
                failures.append(f"{width}x{height} {field}: focus {app.focused}")
                continue
            for _ in range(6):
                await pilot.pause()
            fields = form.query_one("#form-fields").region
            buttons = form.query_one("#form-buttons").region
            frame = form.query_one("#machine-form").region
            error = form.query_one(f"#form-{field}-error", Static)
            problems = []
            if not error.display:
                problems.append("error row hidden")
            if target.region.height <= fields.height and not fields.contains_region(
                target.region
            ):
                problems.append(f"field {target.region} outside {fields}")
            if not (
                app.screen.region.contains_region(buttons)
                and frame.contains_region(buttons)
                and buttons.y >= fields.bottom
            ):
                problems.append(f"buttons {buttons} frame {frame}")
            if problems:
                failures.append(f"{width}x{height} {field}: {'; '.join(problems)}")
    app.pop_screen()
    report(
        "BOUNDED",
        "failed-save-shows-its-field",
        f"widths {WIDTHS} x heights {HEIGHTS} x one invalid value in each of the "
        f"{len(FAILING)} fields: focus on that field, its error shown, the field "
        "inside the scrolled fields, the buttons inside frame and screen",
        failures,
    )


def choices(count: int) -> tuple[KeyChoice, ...]:
    return tuple(
        KeyChoice(
            Path(f"/fictional/id_key{index}"),
            f"Key {index}",
            note=f"Note {index}" if index % 2 else None,
        )
        for index in range(count)
    )


def picker_state(picker: KeySetup, warning: str | None) -> list[str]:
    options = picker.query_one(OptionList)
    index = options.highlighted
    marked = [
        position
        for position in range(options.option_count)
        if str(options.get_option_at_index(position).prompt).startswith("▌")
    ]
    problems = []
    if index is None or marked != [index]:
        problems.append(f"highlighted {index}, marked {marked}")
    else:
        note = picker.choices[index].note or warning or ""
        if str(picker.query_one("#key-note", Static).content) != note:
            problems.append(f"note for {index}")
    return problems


MACHINE = Machine("box", "Box", alias="box-host")
KEYS = ("up", "down", "home", "end", "pagedown")


async def picker_marker(app, pilot) -> None:
    failures = []
    count_seq = 0
    for count, warning in itertools.product((1, 3, 9), (None, "Warning")):
        picker = await push(app, pilot, KeySetup(MACHINE, choices(count), warning))
        for size in range(4):
            for keys in itertools.product(KEYS, repeat=size):
                count_seq += 1
                await pilot.press("home")
                for key in keys:
                    await pilot.press(key)
                    problems = picker_state(picker, warning)
                    if problems:
                        failures.append(f"{count} {warning} {keys}: {problems}")
        app.pop_screen()
        await wait_for(pilot, lambda picker=picker: app.screen is not picker)
        for target, windows in itertools.product(range(count), (False, True)):
            plans: list[object] = []
            picker = KeySetup(MACHINE, choices(count), warning)
            await push(app, pilot, picker, plans.append)
            for _ in range(target):
                await pilot.press("down")
            if windows:
                await pilot.press("tab", "down", "space", "shift+tab")
            await pilot.press("enter")
            await wait_for(pilot, lambda plans=plans: bool(plans))
            if plans != [KeyPlan(picker.choices[target], windows)]:
                failures.append(f"{count} enter at {target} {windows=}: {plans}")
    report(
        "BOUNDED",
        "picker-marks-the-highlighted-key",
        f"1, 3 or 9 keys x warning or not x every sequence of 0 to 3 keys over "
        f"{KEYS} after Home ({count_seq}): one marker, on the highlighted key, and "
        "its note; Enter at each key, POSIX or Windows, returns that plan",
        failures,
    )


EDIT_LINKS = (
    (),
    (Link("Docs", "https://docs.example/"),),
    (
        Link("Two  words\tand tab", "http://192.0.2.1:8080/x"),
        Link("Ünïcode ☃", "https://[2001:db8::1]/"),
    ),
)
URL = "https://docs.example/"
EDIT_NAMES = ("Box", " Box ", "Box\nsecond line")


def edit_catalogue() -> Iterator[Machine]:
    for name, alias, links in itertools.product(
        EDIT_NAMES, ("h", "A.b_c-9"), EDIT_LINKS
    ):
        yield Machine("box", name, alias=alias, links=links)
    for name, user, addresses, port, key, export, links in itertools.product(
        EDIT_NAMES,
        (None, "_u.v-1"),
        (("192.0.2.1",), ("2001:db8::1", "box.example", "a_b-c.example")),
        (None, 1, 65535),
        (None, "~/my key", "C:\\keys\\box"),
        (False, True),
        EDIT_LINKS,
    ):
        yield Machine(
            "web-1",
            name,
            user=user,
            addresses=addresses,
            port=port,
            key=key,
            export_alias=export,
            links=links,
        )


async def edit_round_trip(app, pilot) -> None:
    failures = []
    form = await push(app, pilot, new_form())
    count = 0
    for machine in edit_catalogue():
        count += 1
        form.machine = machine
        await form.recompose()
        if form._check() != (machine, None, "") and len(failures) < 5:
            failures.append(f"{machine}: {form._check()}")
    # docs/guide.md: a link name is "any text with at least one non-space
    # character", and the form "checks each value with the same rules as the
    # file". One link per line, each line stripped, cannot hold these.
    open_failures = []
    for name in ("0\r", " Docs", "Docs\u2028v2"):
        machine = Machine("lab", "Lab", alias="lab-host", links=(Link(name, URL),))
        form.machine = machine
        await form.recompose()
        if form._check() != (machine, None, ""):
            open_failures.append(f"link name {name!r} gives {form._check()}")
    app.pop_screen()
    report(
        "BOUNDED",
        "unchanged-edit-keeps-any-link-name",
        "link names '0\\r', ' Docs' and 'Docs\\u2028v2', all loader-valid",
        open_failures,
    )
    report(
        "BOUNDED",
        "unchanged-edit-keeps-the-machine",
        f"{count} machines: every combination of 3 names, 2 aliases or the direct "
        "fields (2 users, 2 address lists, 3 ports, 3 keys, export) and 3 link "
        "lists whose names are one stripped line",
        failures,
    )


async def on_screen() -> None:
    app = Host()
    async with app.run_test(size=(80, 24)) as pilot:
        await edit_round_trip(app, pilot)
        await answers_once(app, pilot)
        await picker_marker(app, pilot)
        await focus_after_failed_save(app, pilot)


def main() -> int:
    # Nothing here reads them; set as the project's rules ask for any app run.
    home = tempfile.mkdtemp(prefix="forms-proofs-")
    for name in ("APPDATA", "XDG_CONFIG_HOME", "SSH_WORKBENCH_SSH_DIR"):
        os.environ[name] = os.path.join(home, name.lower())
    port_entry()
    field_rules()
    crosshair_port(60)
    asyncio.run(on_screen())
    return 1 if REFUTED else 0


if __name__ == "__main__":
    sys.exit(main())
