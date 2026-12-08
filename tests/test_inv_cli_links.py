"""Implicit invariants of cli.py, links.py, display.py and __main__.py.

Each test states one invariant for a whole input domain. The heavier
enumerations behind the same invariants are in scripts/proofs/cli_links.py.
"""

import contextlib
import importlib
import io
import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from importlib.metadata import version
from itertools import product
from pathlib import Path

import pytest
from external_boundaries import EXTERNAL_BOUNDARIES, WINDOWS_OPENER
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from ssh_workbench import cli as cli_module
from ssh_workbench import links
from ssh_workbench.app import SSHWorkbenchApp
from ssh_workbench.config import ConfigError, validate_http_url
from ssh_workbench.display import display_lines, display_text
from ssh_workbench.links import LinkResult, open_link

# Process starters beyond the project's guard list, recorded as well, so a
# dispatch through any of them would show up as an unexpected call.
EXTRA_STARTERS = (
    "os.posix_spawn",
    "os.posix_spawnp",
    "os.execv",
    "os.execvp",
    "os.spawnv",
    "os.popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
)
RECORDED = (*EXTERNAL_BOUNDARIES, WINDOWS_OPENER, *EXTRA_STARTERS)
DEVNULL_RUN = {
    "shell": False,
    "check": False,
    "stdin": subprocess.DEVNULL,
    "stdout": subprocess.DEVNULL,
    "stderr": subprocess.DEVNULL,
    "start_new_session": True,
}

# URL-shaped text: most draws land near the validator's edges.
url_text = st.builds(
    "".join,
    st.tuples(
        st.sampled_from(
            ["http", "https", "HTTP", "hTTpS", "ftp", "file", "javascript", "", "h"]
            + ["-http", "http2", "ht tp", "-", "+http"]
        ),
        st.sampled_from(["://", ":/", ":", "//", ":///", "", ":\\\\", ":/\\"]),
        st.sampled_from(["", "user@", ":pw@", "@", "u:p@", "%40@"]),
        st.one_of(
            st.sampled_from(
                ["example.invalid", "[2001:db8::1]", "[broken", "192.0.2.1", ""]
                + ["exa mple", "-x.invalid", "xn--fsq.invalid", "例え.invalid"]
            ),
            st.text(max_size=8),
        ),
        st.sampled_from(["", ":80", ":0", ":65535", ":65536", ":-1", ":x", ":"]),
        st.text(max_size=16),
    ),
)
# Accepted URLs: an http(s) scheme in any case, a host, optional port, and a
# tail without whitespace, controls or backslashes.
url_tail = st.text(
    st.characters(
        exclude_categories=("Zs", "Zl", "Zp", "Cc", "Cs"), exclude_characters="\\"
    ),
    max_size=16,
).map(lambda tail: "/" + tail)
valid_url = st.builds(
    "".join,
    st.tuples(
        st.sampled_from(["http", "https", "HTTP", "Https", "hTTpS"]),
        st.just("://"),
        st.sampled_from(
            ["example.invalid", "[2001:db8::1]", "192.0.2.1", "例え.invalid", "a"]
        ),
        st.sampled_from(["", ":80", ":8443", ":65535"]),
        url_tail,
    ),
)
any_value = st.one_of(
    valid_url,
    url_text,
    st.text(),
    st.none(),
    st.integers(),
    st.binary(max_size=8),
    st.lists(st.text(max_size=3), max_size=2),
)


@contextlib.contextmanager
def recorded_boundaries(
    respond: Callable[[str, tuple, dict], object],
) -> Iterator[list[tuple[str, tuple, dict]]]:
    """Replace every process, socket and browser entry point with a recorder."""
    calls: list[tuple[str, tuple, dict]] = []

    def recorder(name: str) -> Callable[..., object]:
        def record(*args: object, **kwargs: object) -> object:
            calls.append((name, args, kwargs))
            return respond(name, args, kwargs)

        return record

    with pytest.MonkeyPatch.context() as patch:
        for name in RECORDED:
            owner, attribute = name.rsplit(".", 1)
            patch.setattr(
                importlib.import_module(owner),
                attribute,
                recorder(name),
                raising=False,
            )
        yield calls


def launcher(outcome: object) -> Callable[[str, tuple, dict], object]:
    def respond(name: str, args: tuple, kwargs: dict) -> object:
        if outcome is OSError:
            raise OSError("fictional launch failure")
        if name == "subprocess.run":
            return subprocess.CompletedProcess(args[0], outcome)
        return None

    return respond


def executable(path: Path) -> Path:
    # Never executed: every process entry point is recorded instead.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    path.chmod(0o755)
    return path


# 1 ---------------------------------------------------------------------------


@given(any_value)
def test_validator_returns_the_same_http_url_or_raises_config_error(
    value: object,
) -> None:
    """Rejection is always ConfigError; acceptance returns the very object,
    and it begins with http:// or https:// in any case, so it can never be
    read as an option."""
    try:
        result = validate_http_url(value)
    except ConfigError:
        event("rejected")
        return
    event("accepted")
    assert result is value
    assert isinstance(value, str)
    assert value[:7].lower() == "http://" or value[:8].lower() == "https://"


# 2 ---------------------------------------------------------------------------


@given(
    value=any_value,
    platform=st.sampled_from(["win32", "linux"]),
    returncode=st.sampled_from([0, 1, -15]),
)
def test_only_a_validated_url_reaches_an_opener_and_reaches_it_exactly(
    value: object, platform: str, returncode: int
) -> None:
    with tempfile.TemporaryDirectory() as folder:
        gio = executable(Path(folder) / "bin" / "gio")
        with (
            pytest.MonkeyPatch.context() as patch,
            recorded_boundaries(launcher(returncode)) as calls,
        ):
            patch.setattr(links.sys, "platform", platform)
            patch.setenv("DISPLAY", ":fixture")
            patch.setenv("PATH", str(gio.parent))
            patch.setenv("BROWSER", "fictional-browser --new-window")
            result = open_link(value)

    try:
        validate_http_url(value)
    except ConfigError:
        event("not dispatched")
        assert result is (LinkResult.MISSING if value is None else LinkResult.INVALID)
        assert calls == []
        return
    event(f"dispatched on {platform}")
    if platform == "win32":
        assert calls == [(WINDOWS_OPENER, (value,), {})]
        assert calls[0][1][0] is value
        assert result is LinkResult.ACCEPTED
    else:
        assert calls == [
            ("subprocess.run", ([str(gio), "open", "--", value],), DEVNULL_RUN)
        ]
        assert calls[0][1][0][3] is value
        assert result is (LinkResult.ACCEPTED if returncode == 0 else LinkResult.FAILED)


# 3 ---------------------------------------------------------------------------

PLATFORMS = ("win32", "linux", "darwin", "cygwin", "freebsd14", "emscripten")
DISPLAY_VALUES = (None, "", ":fixture")
GIO_PLACES = ("absolute", "relative-only", "none")
URLS = ("https://example.invalid/a%20b?q=1#x", "javascript:alert(1)", None)
OUTCOMES = (0, 7, OSError)


def test_dispatch_uses_only_startfile_or_gio_in_every_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustive over platform x DISPLAY x WAYLAND_DISPLAY x BROWSER x where
    gio is x URL kind x launcher outcome (2916 cases)."""
    installed = executable(tmp_path / "abs-bin" / "gio")
    executable(tmp_path / "gio")
    executable(tmp_path / "rel-bin" / "gio")
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    paths = {
        "absolute": [str(installed.parent)],
        "relative-only": [os.curdir, "rel-bin", "", str(empty)],
        "none": [str(empty)],
    }
    monkeypatch.chdir(tmp_path)
    grid = product(
        PLATFORMS, DISPLAY_VALUES, DISPLAY_VALUES, (None, "fictional-browser -x")
    )
    cases = 0
    for (platform, display, wayland, browser), place, url, outcome in product(
        grid, GIO_PLACES, URLS, OUTCOMES
    ):
        with (
            pytest.MonkeyPatch.context() as patch,
            recorded_boundaries(launcher(outcome)) as calls,
        ):
            patch.setattr(links.sys, "platform", platform)
            for name, setting in (
                ("DISPLAY", display),
                ("WAYLAND_DISPLAY", wayland),
                ("BROWSER", browser),
            ):
                if setting is None:
                    patch.delenv(name, raising=False)
                else:
                    patch.setenv(name, setting)
            patch.setenv("PATH", os.pathsep.join(paths[place]))
            result = open_link(url)
        cases += 1
        case = (platform, display, wayland, browser, place, url, outcome)

        if url is None or not url.startswith("https"):
            expected_calls = []
            expected = LinkResult.MISSING if url is None else LinkResult.INVALID
        elif platform == "win32":
            expected_calls = [(WINDOWS_OPENER, (url,), {})]
            expected = LinkResult.FAILED if outcome is OSError else LinkResult.ACCEPTED
        elif platform == "linux" and (display or wayland) and place == "absolute":
            argv = [str(installed), "open", "--", url]
            expected_calls = [("subprocess.run", (argv,), DEVNULL_RUN)]
            expected = LinkResult.ACCEPTED if outcome == 0 else LinkResult.FAILED
        else:
            expected_calls = []
            expected = LinkResult.UNAVAILABLE
        assert (result, calls) == (expected, expected_calls), case
    assert cases == 2916


# 4 ---------------------------------------------------------------------------

# os.access ignores X_OK on Windows, where every file is executable, so a gio
# that is not executable can only be built on POSIX.
ENTRY_KINDS = tuple(
    kind
    for kind in (
        "abs-gio",
        "abs-none",
        "abs-not-executable",
        "abs-gio-folder",
        "dot",
        "empty",
        "rel-gio",
    )
    if os.name == "posix" or kind != "abs-not-executable"
)


def test_gio_is_the_first_absolute_path_entry_that_holds_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustive over every PATH of 0 to 3 entries drawn from seven entry
    kinds (400 PATHs; six and 259 on Windows), with an executable gio in the
    working folder."""
    executable(tmp_path / "gio")
    entries: dict[tuple[str, int], str] = {}
    for kind, position in product(ENTRY_KINDS, range(3)):
        folder = tmp_path / f"{kind}-{position}"
        folder.mkdir()
        if kind in ("abs-gio", "rel-gio"):
            executable(folder / "gio")
        elif kind == "abs-not-executable":
            (folder / "gio").write_bytes(b"")
            (folder / "gio").chmod(0o644)
        elif kind == "abs-gio-folder":
            (folder / "gio").mkdir()
        entries[kind, position] = {
            "dot": os.curdir,
            "empty": "",
            "rel-gio": folder.name,
        }.get(kind, str(folder))
    monkeypatch.chdir(tmp_path)
    url = "https://example.invalid/docs"
    checked = 0
    for length in range(4):
        for kinds in product(ENTRY_KINDS, repeat=length):
            path = [entries[kind, index] for index, kind in enumerate(kinds)]
            with (
                pytest.MonkeyPatch.context() as patch,
                recorded_boundaries(launcher(0)) as calls,
            ):
                patch.setattr(links.sys, "platform", "linux")
                patch.setenv("DISPLAY", ":fixture")
                patch.setenv("PATH", os.pathsep.join(path))
                result = open_link(url)
            first = next(
                (index for index, kind in enumerate(kinds) if kind == "abs-gio"), None
            )
            if first is None:
                assert (result, calls) == (LinkResult.UNAVAILABLE, []), kinds
            else:
                gio = os.path.join(path[first], "gio")
                argv = [gio, "open", "--", url]
                assert calls == [("subprocess.run", (argv,), DEVNULL_RUN)], kinds
                assert result is LinkResult.ACCEPTED
            checked += 1
    assert checked == (400 if os.name == "posix" else 259)


# 5 and 6 ---------------------------------------------------------------------


@given(st.text())
def test_display_text_is_printable_one_line_and_identity_only_on_printable(
    value: str,
) -> None:
    shown = display_text(value)
    assert shown.isprintable()
    assert "\n" not in shown
    assert (shown == value) is value.isprintable()


@given(st.lists(st.text(), min_size=1))
def test_display_lines_gives_one_line_per_value(values: list[str]) -> None:
    shown = display_lines(iter(values))
    assert shown.split("\n") == [display_text(value) for value in values]


# 7 ---------------------------------------------------------------------------

HELP_ENCODINGS = ("utf-8", "cp1252", "ascii", "latin-1", "cp437", "cp850")
path_text = st.text(
    st.characters(exclude_categories=("Cs",), exclude_characters="\x00"), max_size=24
)
# Makes any path text absolute on the running system: a path that starts with
# "/" has no drive on Windows, and the app ignores a relative XDG_CONFIG_HOME.
ABSOLUTE_START = "/" if os.name == "posix" else "C:\\"


def visible(text: str, encoding: str) -> str:
    """An independent oracle for the help's path line."""
    shown = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)
    return shown.encode(encoding, "backslashreplace").decode(encoding)


@contextlib.contextmanager
def plain_terminal(patch: pytest.MonkeyPatch, columns: int) -> Iterator[None]:
    patch.setenv("COLUMNS", str(columns))
    patch.setenv("NO_COLOR", "1")
    patch.delenv("FORCE_COLOR", raising=False)
    yield


@example(root="100%(prog)s %", encoding="cp1252", columns=20)
@example(root="a%(prog)", encoding="ascii", columns=20)
@given(
    root=path_text,
    encoding=st.sampled_from(HELP_ENCODINGS),
    columns=st.integers(20, 200),
)
def test_help_shows_the_default_path_verbatim_on_its_own_line(
    root: str, encoding: str, columns: int
) -> None:
    """Any absolute XDG_CONFIG_HOME, any listed stdout encoding, any width:
    --help exits 0, writes only encodable text, and the line after the
    heading is the visible default path, with no % expansion or wrapping."""
    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding=encoding, errors="strict", newline="\n")
    with pytest.MonkeyPatch.context() as patch, plain_terminal(patch, columns):
        patch.setattr(cli_module.sys, "platform", "linux")
        patch.setenv("XDG_CONFIG_HOME", ABSOLUTE_START + root)
        expected = Path(ABSOLUTE_START + root) / "ssh-workbench" / "machines.toml"
        with contextlib.redirect_stdout(stdout), pytest.raises(SystemExit) as raised:
            cli_module.main(["--help"])
        stdout.flush()
    assert raised.value.code == 0
    lines = raw.getvalue().decode(encoding).split("\n")
    heading = lines.index("Default machine file:")
    assert lines[heading + 1] == "  " + visible(str(expected), encoding)


# 8 ---------------------------------------------------------------------------

VALID_FILE = (
    'schema_version = 2\n[[machines]]\nid = "first"\n'
    'name = "First"\nalias = "fictional-first"\n'
)
TOKENS = (
    "--config",
    "--version",
    "--help",
    "-h",
    "--",
    "-",
    "--conf",
    "--v",
    "--he",
    "--connect",
    "positional",
    "",
    "-x",
    "<valid>",
    "<missing>",
    "<invalid>",
    "<folder>",
    "--config=<valid>",
)


def snapshot(folder: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
        for path in sorted(folder.rglob("*"))
    }


def run_main(
    tokens: tuple[str, ...] | list[str], default: str
) -> tuple[object, str, str, list[SSHWorkbenchApp], Path]:
    """Run cli.main in a fresh fictional sandbox; report the outcome."""
    started: list[SSHWorkbenchApp] = []

    def capture_run(app: SSHWorkbenchApp) -> None:
        started.append(app)
        app.exit(return_code=0)

    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "valid.toml").write_text(VALID_FILE, encoding="utf-8")
        (folder / "invalid.toml").write_text("fictional = [", encoding="utf-8")
        (folder / "folder").mkdir()
        user = folder / "user" / "ssh-workbench"
        user.mkdir(parents=True)
        if default != "absent":
            text = VALID_FILE if default == "valid" else "fictional = ["
            (user / "machines.toml").write_text(text, encoding="utf-8")
        before = snapshot(folder)
        argv = [
            token.replace("<valid>", str(folder / "valid.toml"))
            .replace("<missing>", str(folder / "missing.toml"))
            .replace("<invalid>", str(folder / "invalid.toml"))
            .replace("<folder>", str(folder / "folder"))
            for token in tokens
        ]
        out, err = io.StringIO(), io.StringIO()
        with (
            pytest.MonkeyPatch.context() as patch,
            plain_terminal(patch, 80),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            patch.setattr(SSHWorkbenchApp, "run", capture_run)
            patch.setenv("XDG_CONFIG_HOME", str(folder / "user"))
            patch.setenv("APPDATA", str(folder / "user"))
            patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "ssh"))
            try:
                outcome: object = ("return", cli_module.main(argv))
            except SystemExit as stop:
                outcome = ("exit", stop.code)
        assert snapshot(folder) == before, "main changed a file"
        return outcome, out.getvalue(), err.getvalue(), started, folder


def check_outcome(
    outcome: object, out: str, err: str, started: list[SSHWorkbenchApp]
) -> None:
    usage = "usage: ssh-workbench"
    if outcome == ("return", 0):
        assert len(started) == 1
    elif outcome == ("exit", 0):
        assert started == [] and err == ""
        assert (
            out.startswith(usage)
            or out == f"ssh-workbench {version('ssh-workbench')}\n"
        )
    else:
        assert outcome == ("exit", 2)
        assert started == [] and out == ""
        assert err.startswith(usage) and "ssh-workbench: error: " in err


@settings(max_examples=60)
@given(
    tokens=st.lists(st.sampled_from(TOKENS), max_size=4),
    default=st.sampled_from(["absent", "valid", "invalid"]),
)
def test_every_argv_ends_in_one_of_three_outcomes_without_writing(
    tokens: list[str], default: str
) -> None:
    """main returns 0 having started the app once, or exits 0 with help or the
    version, or exits 2 with a usage error; never another exception, and no
    file in the sandbox is created or changed."""
    outcome, out, err, started, _ = run_main(tokens, default)
    event(repr(outcome))
    check_outcome(outcome, out, err, started)


# 9 ---------------------------------------------------------------------------

MARKER = "zqmarker"
marked_string = st.sampled_from(
    [MARKER, f"{MARKER}-1", f"https://{MARKER}.invalid/", f"--{MARKER}"]
    + [f"{MARKER}@x", f"{MARKER}\x1b", f"{MARKER} x", f"192.0.2.{MARKER}"]
    + [f"http://u:{MARKER}@x.invalid", f"~/{MARKER}"]
)
field_value = st.one_of(
    marked_string,
    st.integers(-2, 70000),
    st.booleans(),
    st.lists(marked_string, max_size=2),
)
# Mostly valid identifiers and schema-specific fields, so most files get past
# the first checks and fail, if at all, deep inside a machine or link.
valid_id = st.sampled_from([MARKER, f"{MARKER}-1", f"{MARKER}-2"])
SCHEMA_FIELDS = {
    1: ("ssh_alias", "repository", "documentation"),
    2: ("alias", "user", "addresses", "port", "key", "export_alias"),
}


def machine_table(schema: int) -> st.SearchStrategy[dict[str, object]]:
    fields = (*SCHEMA_FIELDS[schema], f"{MARKER}_field")
    return st.fixed_dictionaries(
        {"id": st.one_of(valid_id, marked_string), "name": marked_string},
        optional={field: field_value for field in fields},
    )


link_table = st.fixed_dictionaries(
    {},
    optional={
        "name": st.one_of(marked_string, field_value),
        "url": st.one_of(marked_string, field_value),
        f"{MARKER}_link": field_value,
    },
)
documents = st.sampled_from([1, 2, 1, 2, 3, '"2"']).flatmap(
    lambda schema: st.tuples(
        st.just(schema),
        st.lists(
            st.tuples(
                machine_table(2 if schema != 1 else 1),
                st.lists(link_table, max_size=2) if schema != 1 else st.just([]),
            ),
            max_size=3,
        ),
    )
)


def toml_table(header: str, table: dict[str, object]) -> str:
    # JSON strings, integers, booleans and arrays are valid TOML values.
    body = "".join(f"{key} = {json.dumps(value)}\n" for key, value in table.items())
    return f"{header}\n{body}"


@settings(max_examples=60)
@given(document=documents, as_default=st.booleans())
def test_configuration_errors_never_echo_the_files_values_or_path(
    document: tuple[object, list[tuple[dict[str, object], list[dict[str, object]]]]],
    as_default: bool,
) -> None:
    schema, machines = document
    array = "projects" if schema == 1 else "machines"
    text = f"schema_version = {schema}\n" + "".join(
        toml_table(f"[[{array}]]", table)
        + "".join(toml_table(f"[[{array}.links]]", link) for link in link_list)
        for table, link_list in machines
    )
    started: list[SSHWorkbenchApp] = []

    def capture_run(app: SSHWorkbenchApp) -> None:
        started.append(app)
        app.exit(return_code=0)

    with tempfile.TemporaryDirectory(prefix=f"{MARKER}-") as name:
        folder = Path(name)
        user = folder / "user"
        path = (
            user / "ssh-workbench" / "machines.toml"
            if as_default
            else folder / f"{MARKER}.toml"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        err = io.StringIO()
        with (
            pytest.MonkeyPatch.context() as patch,
            contextlib.redirect_stderr(err),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            patch.setattr(SSHWorkbenchApp, "run", capture_run)
            patch.setenv("XDG_CONFIG_HOME", str(user))
            patch.setenv("SSH_WORKBENCH_SSH_DIR", str(folder / "ssh"))
            try:
                code = cli_module.main([] if as_default else ["--config", str(path)])
            except SystemExit as stop:
                code = stop.code
        assert path.read_text(encoding="utf-8") == text
    event(f"exit {code}")
    if code == 0:
        assert len(started) == 1
        return
    assert code == 2 and started == []
    message = err.getvalue()
    detail = message.rpartition("error: ")[2].removeprefix(
        "default configuration file: "
    )
    event(detail.split(":")[0])
    assert "error: " in message
    assert MARKER not in message
    assert "Traceback" not in message


# 10 --------------------------------------------------------------------------

env_value = st.one_of(
    st.none(),
    st.text(
        st.characters(exclude_categories=("Cs",), exclude_characters="\x00"),
        max_size=12,
    ),
    # Each system reads one of the two fictional folders as absolute.
    st.sampled_from(
        ["/fictional/config", "C:\\fictional\\config", "relative", "./x", "~/x", "/"]
    ),
)


@given(
    platform=st.sampled_from(["win32", "linux", "darwin"]),
    appdata=env_value,
    xdg=env_value,
    home=st.sampled_from(["/fictional/home", "C:\\fictional\\home", None]),
)
def test_default_path_is_absolute_and_ends_in_the_machine_file(
    platform: str, appdata: str | None, xdg: str | None, home: str | None
) -> None:
    def fictional_home() -> Path:
        if home is None:
            raise RuntimeError("Could not determine home directory.")
        return Path(home)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli_module.sys, "platform", platform)
        patch.setattr(Path, "home", fictional_home)
        for name, setting in (("APPDATA", appdata), ("XDG_CONFIG_HOME", xdg)):
            if setting is None:
                patch.delenv(name, raising=False)
            else:
                patch.setenv(name, setting)
        result = cli_module.default_config_path()

    chosen = appdata if platform == "win32" else xdg
    if chosen is not None and Path(chosen).is_absolute():
        assert result == Path(chosen) / "ssh-workbench" / "machines.toml"
    elif platform != "win32" and home is not None and Path(home).is_absolute():
        assert result == Path(home) / ".config" / "ssh-workbench" / "machines.toml"
    else:
        assert result is None
