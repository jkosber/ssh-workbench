"""Read and validate machine files without using their aliases, addresses or links."""

import ipaddress
import re
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit


class ConfigError(ValueError):
    """A configuration cannot be read, parsed or validated."""


@dataclass(frozen=True)
class Link:
    name: str
    url: str


@dataclass(frozen=True)
class Machine:
    """Either an SSH alias, or addresses with an optional user, port and key."""

    id: str
    name: str
    alias: str | None = None
    user: str | None = None
    addresses: tuple[str, ...] = ()
    port: int | None = None
    key: str | None = None
    links: tuple[Link, ...] = ()
    # Also written to Workbench's own SSH config file as `Host <id>`.
    export_alias: bool = False


_MACHINE_FIELDS = {
    "id",
    "name",
    "alias",
    "user",
    "addresses",
    "port",
    "key",
    "links",
    "export_alias",
}
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?"
_ALIAS_RULE = (
    "start with an ASCII letter/digit; "
    "use only ASCII letters/digits, dots, underscores or hyphens"
)


def read_machine_text(path: Path) -> str:
    """Read the file's UTF-8 text without a byte-order mark; never parse it."""
    # Windows reports reading a folder as permission denied; name the real cause.
    if path.is_dir():
        raise ConfigError("configuration: expected a file, got a directory")
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError("configuration: file not found") from None
    except PermissionError:
        raise ConfigError("configuration: permission denied") from None
    except IsADirectoryError:
        raise ConfigError("configuration: expected a file, got a directory") from None
    except OSError:
        raise ConfigError("configuration: could not read file") from None
    except UnicodeDecodeError:
        raise ConfigError("configuration: expected UTF-8 text") from None
    except ValueError:
        raise ConfigError("configuration: invalid file path") from None
    # Some Windows editors and PowerShell 5.1 prefix UTF-8 with a byte-order mark.
    return text.removeprefix("﻿")


def _parse_toml(text: str) -> dict[str, object]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        # Parser messages can contain keys or values from the private document.
        raise ConfigError(
            f"TOML: invalid syntax at line {error.lineno}, column {error.colno}"
        ) from None
    except RecursionError, ValueError:
        # Nesting, dotted keys or integer digits beyond the parser's limits.
        raise ConfigError("TOML: could not parse the file") from None


def load_machines(path: Path) -> list[Machine]:
    """Read only the supplied UTF-8 file; never create or modify it."""
    return read_machines(path)[0]


def read_machines(path: Path) -> tuple[list[Machine], str]:
    """Load the file and also return its text, to detect later outside changes."""
    text = read_machine_text(path)
    return parse_machines(text), text


def format_machines(machines: Sequence[Machine]) -> str:
    """Write schema 2 TOML that parse_machines reads back as the same records."""
    if not machines:
        return "schema_version = 2\nmachines = []\n"
    blocks = ["schema_version = 2\n"]
    for machine in machines:
        lines = [
            "[[machines]]",
            f"id = {_toml_string(machine.id)}",
            f"name = {_toml_string(machine.name)}",
        ]
        if machine.alias is not None:
            lines.append(f"alias = {_toml_string(machine.alias)}")
        else:
            if machine.user is not None:
                lines.append(f"user = {_toml_string(machine.user)}")
            addresses = ", ".join(_toml_string(value) for value in machine.addresses)
            lines.append(f"addresses = [{addresses}]")
            if machine.port is not None:
                lines.append(f"port = {machine.port}")
            if machine.key is not None:
                lines.append(f"key = {_toml_string(machine.key)}")
            if machine.export_alias:
                lines.append("export_alias = true")
        blocks.append("\n".join(lines) + "\n")
        for link in machine.links:
            blocks.append(
                "[[machines.links]]\n"
                f"name = {_toml_string(link.name)}\nurl = {_toml_string(link.url)}\n"
            )
    return "\n".join(blocks)


_TOML_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


def _toml_string(value: str) -> str:
    """A TOML basic string with every control character escaped."""
    return '"' + "".join(_toml_character(character) for character in value) + '"'


def _toml_character(character: str) -> str:
    if character in _TOML_ESCAPES:
        return _TOML_ESCAPES[character]
    if unicodedata.category(character) == "Cc":
        return f"\\u{ord(character):04X}"
    return character


def parse_machines(text: str) -> list[Machine]:
    """Parse a schema 1 or 2 file, preserving machine order and values."""
    data = _parse_toml(text)
    if "schema_version" not in data:
        raise ConfigError("schema_version: required field is missing")
    version = data["schema_version"]
    # `type`, not isinstance: a TOML boolean is a Python int too.
    if type(version) is not int or version not in (1, 2):
        raise ConfigError("schema_version: expected integer 1 or 2")
    if version == 1:
        return _projects_as_machines(data)
    return _validate_machines(data)


def is_valid_ssh_alias(value: object) -> bool:
    """Share the schema's alias rule with the native process boundary."""
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) is not None
    )


def is_valid_machine_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) is not None
    )


def is_valid_user(value: object) -> bool:
    """One SSH login name: never an option, an `@` destination or two arguments."""
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", value) is not None
    )


def is_valid_address(value: object) -> bool:
    """An IP address without a zone, or a hostname of letter/digit labels."""
    if not isinstance(value, str) or "%" in value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        return True
    return (
        len(value) <= 253
        and re.fullmatch(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*", value) is not None
        # Digits and dots that are not a valid IPv4 address are a typo, not a host.
        and re.fullmatch(r"[0-9.]+", value) is None
    )


def is_valid_port(value: object) -> bool:
    return type(value) is int and 1 <= value <= 65535


def is_valid_key_path(value: object) -> bool:
    """A private key path SSH reads literally.

    OpenSSH checks the raw -i path before expanding `%` and `${}` codes, so
    neither can be passed safely. Either platform's absolute form is accepted
    because one machine file may be shared between Windows and Linux.
    """
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or not value.isprintable()
        or any(text in value for text in ('"', "%", "${"))
        or value.lower().endswith(".pub")
        # ntpath reads any character before a colon as a drive, `-:` included.
        or value.startswith("-")
    ):
        return False
    if value.startswith(("~/", "~\\")):
        # The rest stays inside the home folder: no second root, no `..`, `.`
        # or empty part, and no part Windows reads as a drive, where
        # Path.joinpath would start again.
        return all(
            part not in ("", ".", "..") and not PureWindowsPath(part).drive
            for part in re.split(r"[\\/]", value[2:])
        )
    # A root such as `/`, `C:\` or `\\server\share\` names no file, and a path
    # that ends in `..` names a folder.
    paths = [
        path
        for path in (PureWindowsPath(value), PurePosixPath(value))
        if path.is_absolute()
    ]
    return bool(paths) and all(path.name not in ("", "..") for path in paths)


def _projects_as_machines(data: dict[str, object]) -> list[Machine]:
    """Schema 1 projects become alias machines with named links."""
    _check_fields(data, {"schema_version", "projects"}, "configuration")
    if "projects" not in data:
        raise ConfigError("projects: required array is missing")
    entries = data["projects"]
    if not isinstance(entries, list):
        raise ConfigError("projects: expected an array of project tables")

    machines = []
    identifiers: dict[str, int] = {}
    for index, entry in enumerate(entries, start=1):
        location = f"projects[{index}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{location}: expected a project table")
        _check_fields(
            entry, {"id", "name", "ssh_alias", "repository", "documentation"}, location
        )
        identifier = _identifier(entry, "projects", index, identifiers)
        name = _string(entry, "name", location)
        alias = _string(entry, "ssh_alias", location)
        if not is_valid_ssh_alias(alias):
            raise ConfigError(f"{location}.ssh_alias: {_ALIAS_RULE}")
        links = []
        for field in ("repository", "documentation"):
            url = _optional_url(entry, field, location)
            if url is not None:
                links.append(Link(field.title(), url))
        machines.append(Machine(identifier, name, alias=alias, links=tuple(links)))
    return machines


def _validate_machines(data: dict[str, object]) -> list[Machine]:
    _check_fields(data, {"schema_version", "machines"}, "configuration")
    if "machines" not in data:
        raise ConfigError("machines: required array is missing")
    entries = data["machines"]
    if not isinstance(entries, list):
        raise ConfigError("machines: expected an array of machine tables")

    machines = []
    identifiers: dict[str, int] = {}
    for index, entry in enumerate(entries, start=1):
        location = f"machines[{index}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{location}: expected a machine table")
        machine = validate_machine(entry, location)
        if machine.id in identifiers:
            raise ConfigError(
                f"{location}.id: duplicate of machines[{identifiers[machine.id]}].id"
            )
        identifiers[machine.id] = index
        machines.append(machine)
    return machines


def validate_machine(entry: dict[str, object], location: str) -> Machine:
    """Check one machine table with the loader's rules; IDs are not compared.

    Errors start with `location`, so the edit forms can map them to fields.
    """
    _check_fields(entry, _MACHINE_FIELDS, location)
    identifier = _machine_id(entry, location)
    name = _string(entry, "name", location)
    # An alias's SSH config already decides the user, port and key; taking
    # them here as well would hide which value SSH uses.
    if "alias" in entry and "addresses" in entry:
        raise ConfigError(f"{location}: use either alias or addresses, not both")
    if "alias" in entry:
        for field in ("user", "port", "key", "export_alias"):
            if field in entry:
                raise ConfigError(
                    f"{location}.{field}: only machines with addresses take this field"
                )
        alias = _string(entry, "alias", location)
        if not is_valid_ssh_alias(alias):
            raise ConfigError(f"{location}.alias: {_ALIAS_RULE}")
        connection: dict[str, object] = {"alias": alias}
    elif "addresses" in entry:
        connection = {
            "user": _optional_user(entry, location),
            "addresses": _addresses(entry, location),
            "port": _optional_port(entry, location),
            "key": _optional_key(entry, location),
            "export_alias": _export_alias(entry, location),
        }
    else:
        raise ConfigError(f"{location}: add alias or addresses")
    return Machine(identifier, name, **connection, links=_links(entry, location))


def _machine_id(entry: dict[str, object], location: str) -> str:
    identifier = _string(entry, "id", location)
    if not is_valid_machine_id(identifier):
        raise ConfigError(
            f"{location}.id: use lowercase ASCII letters/digits with single hyphens"
        )
    return identifier


def _identifier(
    entry: dict[str, object], collection: str, index: int, seen: dict[str, int]
) -> str:
    location = f"{collection}[{index}]"
    identifier = _machine_id(entry, location)
    if identifier in seen:
        raise ConfigError(
            f"{location}.id: duplicate of {collection}[{seen[identifier]}].id"
        )
    seen[identifier] = index
    return identifier


def _export_alias(entry: dict[str, object], location: str) -> bool:
    value = entry.get("export_alias", False)
    if type(value) is not bool:
        raise ConfigError(f"{location}.export_alias: expected true or false")
    return value


def _optional_user(entry: dict[str, object], location: str) -> str | None:
    if "user" not in entry:
        return None
    user = _string(entry, "user", location)
    if not is_valid_user(user):
        raise ConfigError(
            f"{location}.user: start with an ASCII letter, digit or underscore; "
            "use only ASCII letters, digits, dots, underscores or hyphens"
        )
    return user


def _addresses(entry: dict[str, object], location: str) -> tuple[str, ...]:
    values = entry["addresses"]
    if not isinstance(values, list) or not values:
        raise ConfigError(f"{location}.addresses: expected a nonempty array of strings")
    seen: dict[str, int] = {}
    for position, address in enumerate(values, start=1):
        where = f"{location}.addresses[{position}]"
        if not is_valid_address(address):
            raise ConfigError(
                f"{where}: expected a hostname or IP address "
                "without spaces, @, ports or a leading dash"
            )
        if address in seen:
            raise ConfigError(
                f"{where}: duplicate of {location}.addresses[{seen[address]}]"
            )
        seen[address] = position
    return tuple(values)


def _optional_port(entry: dict[str, object], location: str) -> int | None:
    if "port" not in entry:
        return None
    if not is_valid_port(entry["port"]):
        raise ConfigError(f"{location}.port: expected an integer from 1 to 65535")
    return entry["port"]


def _optional_key(entry: dict[str, object], location: str) -> str | None:
    if "key" not in entry:
        return None
    key = _string(entry, "key", location)
    if key.lower().endswith(".pub"):
        raise ConfigError(
            f"{location}.key: name the private key file, not its .pub file"
        )
    if not is_valid_key_path(key):
        raise ConfigError(
            f"{location}.key: expected an absolute path or one starting with ~/, "
            "without quotes, %, ${ or control characters"
        )
    return key


def _links(entry: dict[str, object], location: str) -> tuple[Link, ...]:
    if "links" not in entry:
        return ()
    values = entry["links"]
    if not isinstance(values, list):
        raise ConfigError(f"{location}.links: expected an array of link tables")
    links = []
    names: dict[str, int] = {}
    for position, value in enumerate(values, start=1):
        where = f"{location}.links[{position}]"
        if not isinstance(value, dict):
            raise ConfigError(f"{where}: expected a link table")
        _check_fields(value, {"name", "url"}, where)
        name = _string(value, "name", where)
        # The form's links box holds one link per line and splits its text where
        # str.splitlines does, as Textual's TextArea does.
        if name.splitlines() != [name]:
            raise ConfigError(f"{where}.name: expected one line, without line breaks")
        # Names identify the link picker's entries.
        if name in names:
            raise ConfigError(
                f"{where}.name: duplicate of {location}.links[{names[name]}].name"
            )
        names[name] = position
        url = validate_http_url(_string(value, "url", where), f"{where}.url")
        links.append(Link(name, url))
    return tuple(links)


def _check_fields(data: dict[str, object], allowed: set[str], location: str) -> None:
    # Refusing unknown fields catches spelling mistakes.
    if data.keys() - allowed:
        # Unknown keys can also contain private text; show the allowed names only.
        raise ConfigError(
            f"{location}: unknown field; allowed fields: {', '.join(sorted(allowed))}"
        )


def _string(data: dict[str, object], field: str, location: str) -> str:
    if field not in data:
        raise ConfigError(f"{location}.{field}: required field is missing")
    value = data[field]
    # Kept as written, never stripped, so names and references never change
    # silently.
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{location}.{field}: expected a nonempty string")
    return value


def _optional_url(data: dict[str, object], field: str, location: str) -> str | None:
    if field not in data:
        return None
    return validate_http_url(_string(data, field, location), f"{location}.{field}")


def validate_http_url(value: object, location: str = "URL") -> str:
    """Apply the same URL contract when loading and immediately before opening.

    A syntax check only: `urlsplit` is not a full URL validator
    (https://docs.python.org/3.14/library/urllib.parse.html#url-parsing-security),
    and a valid URL says nothing about DNS, reachability or trust. A link stays
    inert until the user opens it.
    """
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{location}: expected a nonempty string")
    message = (
        f"{location}: expected an absolute HTTP/HTTPS URL with a host "
        "and no credentials, whitespace, control characters or backslashes"
    )
    # urlsplit strips some whitespace/controls; browsers can normalize backslashes.
    if any(
        c.isspace() or ord(c) < 32 or 127 <= ord(c) <= 159 or c == "\\" for c in value
    ):
        raise ConfigError(message)
    try:
        url = urlsplit(value)
        _ = url.port  # Accessing this property checks port syntax and range.
    except ValueError:
        raise ConfigError(f"{location}: invalid URL host or port") from None
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
    ):
        raise ConfigError(message)
    return value
