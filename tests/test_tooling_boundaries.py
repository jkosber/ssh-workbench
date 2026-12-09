"""Static checks of the source's boundaries and the tests' hygiene.

Each rule is a function that takes source text and returns its violations as
"file:line: what" strings. Each rule has two tests: the repository has none,
and a seeded violation is reported. An allowlist entry names a place that does
the thing today, so a new place is a visible edit to this file.
"""

import ast
import functools
import inspect
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import textual.app

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "ssh_workbench"
PACKAGE = "ssh_workbench"

# A reference: its line, the dotted name of the class or function around it
# ("" at module level) and the dotted name it resolves to through the imports.
type Reference = tuple[int, str, str]
type Scoped = tuple[str, ast.AST | None, ast.AST]


@functools.cache
def parse(source: str) -> ast.Module:
    return ast.parse(source)


def read_sources(folder: Path, pattern: str = "*.py") -> dict[str, str]:
    """File name to text for the files in one folder."""
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(folder.glob(pattern))
    }


@functools.cache
def scoped(source: str) -> tuple[Scoped, ...]:
    """Every node of a module with the scope around it and the innermost
    function, in source order."""
    found: list[Scoped] = []

    def visit(node: ast.AST, scope: str, function: ast.AST | None) -> None:
        for child in ast.iter_child_nodes(node):
            found.append((scope, function, child))
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = f"{scope}.{child.name}" if scope else child.name
                is_class = isinstance(child, ast.ClassDef)
                visit(child, inner, function if is_class else child)
            else:
                visit(child, scope, function)

    visit(parse(source), "", None)
    return tuple(found)


def import_base(node: ast.ImportFrom) -> str:
    # Modules sit directly in the package, so a relative import names it.
    parts = [PACKAGE] if node.level else []
    return ".".join([*parts, *([node.module] if node.module else [])])


@functools.cache
def bindings(source: str) -> dict[str, str]:
    """Local name to the dotted name an import binds it to."""
    names = {}
    for _, _, node in scoped(source):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
                else:
                    head = alias.name.split(".")[0]
                    names[head] = head
        elif isinstance(node, ast.ImportFrom):
            base = import_base(node)
            for alias in node.names:
                names[alias.asname or alias.name] = f"{base}.{alias.name}"
    return names


def resolve(node: ast.AST, names: dict[str, str]) -> str | None:
    """The dotted name a Name or attribute chain stands for, if an import binds it."""
    attributes = []
    while isinstance(node, ast.Attribute):
        attributes.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in names:
        return None
    return ".".join([names[node.id], *reversed(attributes)])


def callee(node: ast.Call, names: dict[str, str]) -> str | None:
    """A call's resolved dotted name, or the bare name of an unbound function."""
    resolved = resolve(node.func, names)
    if resolved is None and isinstance(node.func, ast.Name):
        return node.func.id
    return resolved


@functools.cache
def references(source: str) -> tuple[Reference, ...]:
    """Imports, importlib and __import__ calls, and uses of imported names."""
    names = bindings(source)
    nodes = scoped(source)
    inner = {id(node.value) for _, _, node in nodes if isinstance(node, ast.Attribute)}
    found = []
    for scope, _, node in nodes:
        if isinstance(node, ast.Import):
            found += [(node.lineno, scope, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = import_base(node)
            found += [(node.lineno, scope, f"{base}.{a.name}") for a in node.names]
        elif isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            if (
                callee(node, names) in ("importlib.import_module", "__import__")
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
            ):
                found.append((node.lineno, scope, first.value))
        if (
            isinstance(node, ast.Attribute | ast.Name)
            and isinstance(node.ctx, ast.Load)
            and id(node) not in inner
        ):
            dotted = resolve(node, names)
            if dotted is not None:
                found.append((node.lineno, scope, dotted))
    return tuple(found)


def names_any(dotted: str, prefixes: tuple[str, ...]) -> bool:
    return any(dotted == p or dotted.startswith(p + ".") for p in prefixes)


def place(file: str, line: int, scope: str) -> str:
    return f"{file}:{line} in {scope or '<module>'}"


def uses(
    sources: dict[str, str],
    forbidden: Callable[[str], bool],
    allowed: frozenset[str] = frozenset(),
) -> list[str]:
    """References that `forbidden` matches, outside the allowed files and
    "file:scope" places."""
    found = []
    for file, source in sources.items():
        for line, scope, dotted in references(source):
            if forbidden(dotted) and not {file, f"{file}:{scope}"} & allowed:
                found.append(f"{place(file, line, scope)}: {dotted}")
    return found


@functools.cache
def calls(source: str) -> tuple[tuple[str, ast.AST | None, ast.Call, str | None], ...]:
    """Each call with its scope, innermost function and callee (see callee)."""
    names = bindings(source)
    return tuple(
        (scope, function, node, callee(node, names))
        for scope, function, node in scoped(source)
        if isinstance(node, ast.Call)
    )


# 1. Network code -----------------------------------------------------------

NETWORK = (
    "socket",
    "ssl",
    "socketserver",
    "http.client",
    "http.server",
    "urllib.request",
    "xmlrpc.client",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
    "asyncio.streams",
    "asyncio.open_connection",
    "asyncio.open_unix_connection",
    "asyncio.start_server",
    "asyncio.start_unix_server",
)
# status.py is Workbench's only network code: TCP port checks.
NETWORK_MODULES = frozenset({"status.py"})
# Event loop methods that connect, listen or look a host up. Code reaches them
# through a loop object, which no import names, so they are found by name.
LOOP_NETWORK = frozenset(
    {
        "create_connection",
        "create_datagram_endpoint",
        "create_server",
        "create_unix_connection",
        "create_unix_server",
        "connect_accepted_socket",
        "sock_connect",
        "getaddrinfo",
        "getnameinfo",
    }
)


def network_violations(sources: dict[str, str]) -> list[str]:
    found = uses(sources, lambda name: names_any(name, NETWORK), NETWORK_MODULES)
    for file, source in sources.items():
        if file in NETWORK_MODULES:
            continue
        for scope, _, node, name in calls(source):
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in LOOP_NETWORK
                and not (name and names_any(name, NETWORK))
            ):
                where = place(file, node.lineno, scope)
                found.append(f"{where}: {ast.unparse(node.func)}")
    return found


def test_only_status_uses_the_network() -> None:
    assert network_violations(read_sources(SRC)) == []


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("import socket\n", "socket"),
        ("import ssl as tls\n", "ssl"),
        ("from socket import create_connection\n", "socket.create_connection"),
        ("from http import client\n", "http.client"),
        ("import urllib.request\n", "urllib.request"),
        ("import importlib\nimportlib.import_module('socket')\n", "socket"),
        ("__import__('smtplib')\n", "smtplib"),
        ("from asyncio import open_connection\n", "asyncio.open_connection"),
    ],
)
def test_network_rule_reports_network_code_outside_status(
    source: str, name: str
) -> None:
    found = network_violations({"app.py": source, "status.py": source})
    assert found and all(item.startswith("app.py:") for item in found)
    assert any(item.endswith(f": {name}") for item in found), found


def test_network_rule_reports_an_event_loop_connection() -> None:
    source = (
        "import asyncio\n\nasync def f(loop, s, P):\n"
        "    await asyncio.get_running_loop().create_connection(P, 'h', 1)\n"
        "    await loop.sock_connect(s, ('h', 1))\n"
        "    await loop.getaddrinfo('h', 1)\n"
    )
    assert network_violations({"app.py": source, "status.py": source}) == [
        "app.py:4 in f: asyncio.get_running_loop().create_connection",
        "app.py:5 in f: loop.sock_connect",
        "app.py:6 in f: loop.getaddrinfo",
    ]


def test_network_rule_reports_a_socket_call_once() -> None:
    source = "import socket\nsocket.create_connection(('h', 1))\n"
    assert network_violations({"app.py": source}) == [
        "app.py:1 in <module>: socket",
        "app.py:2 in <module>: socket.create_connection",
    ]


def test_network_rule_reports_a_use_through_an_alias() -> None:
    source = "import asyncio as aio\n\ndef f():\n    aio.open_connection('h', 1)\n"
    assert network_violations({"app.py": source}) == [
        "app.py:4 in f: asyncio.open_connection"
    ]


# 2. Process and browser entry points ----------------------------------------

# The modules that run native tools: ssh.py runs ssh and ssh-keygen in the
# terminal, status.py runs `ssh -G`, links.py runs gio to open a link.
SUBPROCESS_MODULES = frozenset({"links.py", "ssh.py", "status.py"})
# links.py hands a validated URL to ShellExecute on Windows.
STARTFILE_PLACES = frozenset({"links.py:open_link"})
FORBIDDEN_PROCESS = re.compile(
    r"os\.(system|popen|spawn\w*|exec\w*|posix_spawn\w*|fork\w*)"
    r"|asyncio\.(subprocess\.)?create_subprocess_\w+"
    r"|pty\.(spawn|fork)"
    r"|webbrowser(\..*)?"
)


def process_violations(sources: dict[str, str]) -> list[str]:
    return [
        *uses(
            sources, lambda name: names_any(name, ("subprocess",)), SUBPROCESS_MODULES
        ),
        *uses(sources, lambda name: FORBIDDEN_PROCESS.fullmatch(name) is not None),
        *uses(sources, lambda name: name == "os.startfile", STARTFILE_PLACES),
    ]


def test_process_and_browser_entry_points_stay_in_their_modules() -> None:
    assert process_violations(read_sources(SRC)) == []


@pytest.mark.parametrize(
    ("file", "source", "name"),
    [
        ("app.py", "import subprocess\n", "subprocess"),
        ("app.py", "from subprocess import run\n", "subprocess.run"),
        (
            "app.py",
            "import importlib\nimportlib.import_module('subprocess')\n",
            "subprocess",
        ),
        ("ssh.py", "import os\nos.system('ssh x')\n", "os.system"),
        ("ssh.py", "from os import popen\n", "os.popen"),
        ("ssh.py", "import os\nos.execvp('ssh', ['ssh'])\n", "os.execvp"),
        (
            "ssh.py",
            "import asyncio\nasyncio.create_subprocess_exec('ssh')\n",
            "asyncio.create_subprocess_exec",
        ),
        (
            "ssh.py",
            "from asyncio import create_subprocess_shell\n",
            "asyncio.create_subprocess_shell",
        ),
        ("links.py", "import webbrowser\n", "webbrowser"),
        (
            "links.py",
            "from webbrowser import open_new_tab\n",
            "webbrowser.open_new_tab",
        ),
        (
            "links.py",
            "import os\n\ndef other(u):\n    os.startfile(u)\n",
            "os.startfile",
        ),
        ("app.py", "from os import startfile\n", "os.startfile"),
    ],
)
def test_process_rule_reports_each_entry_point(
    file: str, source: str, name: str
) -> None:
    found = process_violations({file: source})
    assert any(
        item.startswith(f"{file}:") and item.endswith(f": {name}") for item in found
    ), found


def test_process_rule_allows_startfile_only_in_open_link() -> None:
    source = "import os\n\ndef open_link(u):\n    os.startfile(u)\n"
    assert process_violations({"links.py": source}) == []
    assert process_violations({"app.py": source}) == [
        "app.py:4 in open_link: os.startfile"
    ]


# 3. Subprocess arguments ------------------------------------------------------

SUBPROCESS_CALLS = (
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
)
SEQUENCE_TYPES = ("list", "tuple", "Sequence", "collections.abc.Sequence")
# These run their command through a shell whatever they are given, so they are
# reported wherever they appear, in the subprocess modules too.
SHELL_CALLS = ("subprocess.getoutput", "subprocess.getstatusoutput")


def is_argument_list(argument: ast.expr, function: ast.AST | None) -> bool:
    """A list or tuple display, or a name the function binds to one or
    annotates as one."""
    if isinstance(argument, ast.List | ast.Tuple | ast.ListComp):
        return True
    if not isinstance(argument, ast.Name) or not isinstance(
        function, ast.FunctionDef | ast.AsyncFunctionDef
    ):
        return False
    parameters = function.args
    for parameter in [
        *parameters.posonlyargs,
        *parameters.args,
        *parameters.kwonlyargs,
    ]:
        if parameter.arg == argument.id and parameter.annotation is not None:
            return ast.unparse(parameter.annotation).split("[")[0] in SEQUENCE_TYPES
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Assign)
            and [ast.unparse(target) for target in node.targets] == [argument.id]
            and isinstance(node.value, ast.List | ast.Tuple | ast.ListComp)
        ):
            return True
    return False


def subprocess_call_violations(sources: dict[str, str]) -> list[str]:
    found = []
    for file, source in sources.items():
        for scope, function, node, name in calls(source):
            if name not in SUBPROCESS_CALLS:
                continue
            where = place(file, node.lineno, scope)
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}
            command = node.args[0] if node.args else keywords.get("args")
            if command is None or not is_argument_list(command, function):
                found.append(f"{where}: {name} without an argument list")
            shell = keywords.get("shell")
            if shell is not None and not (
                isinstance(shell, ast.Constant) and shell.value is False
            ):
                found.append(f"{where}: {name} with shell={ast.unparse(shell)}")
            for splat in [value for key, value in keywords.items() if key is None]:
                if isinstance(splat, ast.Dict) and "shell" in [
                    getattr(key, "value", None) for key in splat.keys
                ]:
                    found.append(f"{where}: {name} with shell in **kwargs")
    found += [
        f"{item} always runs a shell"
        for item in uses(sources, lambda name: name in SHELL_CALLS)
    ]
    return found


def test_subprocess_calls_pass_argument_lists_without_a_shell() -> None:
    assert subprocess_call_violations(read_sources(SRC)) == []


# Seeded violations of the rule below.
SHELL = "shell=True"  # anti-slop-allow: seeded violation for the shell rule
SHELL_ITEM = "'shell': True"  # anti-slop-allow: seeded violation for the shell rule


@pytest.mark.parametrize(
    ("call", "problem"),
    [
        ("subprocess.run('ssh ' + alias)", "without an argument list"),
        ("subprocess.run(f'ssh {alias}')", "without an argument list"),
        ("subprocess.run('ssh x', shell=False)", "without an argument list"),
        ("subprocess.Popen(' '.join(['ssh', alias]))", "without an argument list"),
        ("subprocess.run(command)", "without an argument list"),
        ("subprocess.run(args='ssh x')", "without an argument list"),
        (f"subprocess.run(['ssh', '--', alias], {SHELL})", f"with {SHELL}"),
        ("subprocess.check_output(['ssh'], shell=flag)", "with shell=flag"),
        (f"subprocess.run(['ssh'], **{{{SHELL_ITEM}}})", "with shell in **kwargs"),
        (f"run(['ssh'], {SHELL})", f"with {SHELL}"),
    ],
)
def test_subprocess_rule_reports_strings_and_shells(call: str, problem: str) -> None:
    source = (
        "import subprocess\nfrom subprocess import run\n\n"
        f"def launch(alias, flag, command: str):\n    {call}\n"
    )
    found = subprocess_call_violations({"ssh.py": source})
    assert len(found) == 1 and found[0].startswith("ssh.py:5 in launch: ")
    assert found[0].endswith(problem), found


@pytest.mark.parametrize("name", ["getoutput", "getstatusoutput"])
@pytest.mark.parametrize("file", ["ssh.py", "app.py"])
def test_subprocess_rule_reports_the_calls_that_always_run_a_shell(
    file: str, name: str
) -> None:
    source = (
        f"import subprocess\nimport subprocess as sp\nfrom subprocess import {name}\n\n"
        f"def launch(alias):\n    subprocess.{name}('ssh ' + alias)\n"
        f"    sp.{name}(['ssh', alias])\n    {name}('ssh')\n"
    )
    assert subprocess_call_violations({file: source}) == [
        f"{file}:3 in <module>: subprocess.{name} always runs a shell",
        f"{file}:6 in launch: subprocess.{name} always runs a shell",
        f"{file}:7 in launch: subprocess.{name} always runs a shell",
        f"{file}:8 in launch: subprocess.{name} always runs a shell",
    ]


def test_subprocess_rule_accepts_a_getoutput_of_its_own() -> None:
    source = "def getoutput(command):\n    return command\n\ngetoutput('ssh x')\n"
    assert subprocess_call_violations({"ssh.py": source}) == []


def test_subprocess_rule_accepts_lists_named_or_annotated_as_lists() -> None:
    source = (
        "import subprocess\n\n"
        "def a(arguments: list[str]):\n    subprocess.run(arguments, shell=False)\n"
        "def b(alias):\n    command = ['ssh', '-G']\n"
        "    subprocess.run([*command, '--', alias])\n"
    )
    assert subprocess_call_violations({"ssh.py": source}) == []


# 4. Host-key verification ----------------------------------------------------

HOST_KEY_OPTIONS = ("stricthostkeychecking", "userknownhostsfile")


def host_key_violations(sources: dict[str, str]) -> list[str]:
    """String literals naming an ssh option that weakens host-key checks;
    ssh reads option names in any case."""
    found = []
    for file, source in sources.items():
        for node in ast.walk(parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str | bytes):
                text = node.value if isinstance(node.value, str) else repr(node.value)
                for option in HOST_KEY_OPTIONS:
                    if option in text.lower():
                        found.append(f"{file}:{node.lineno}: {option}")
    return found


def test_no_source_or_script_names_a_host_key_option() -> None:
    sources = {
        f"{folder.name}/{name}": text
        for folder in (SRC, ROOT / "scripts")
        for name, text in read_sources(folder).items()
    }
    assert host_key_violations(sources) == []


@pytest.mark.parametrize(
    "source",
    [
        "ARGS = ['-o', 'StrictHostKeyChecking=no']\n",
        "ARGS = ['-oUserKnownHostsFile=/dev/null']\n",
        "OPTION = f'-o stricthostkeychecking={value}'\n",
        "OPTION = 'Strict' 'HostKeyChecking'\n",
        "OPTION = b'StrictHostKeyChecking'\n",
    ],
)
def test_host_key_rule_reports_the_options(source: str) -> None:
    assert len(host_key_violations({"ssh.py": source})) == 1


# 5. File writes ------------------------------------------------------------

WRITING_FUNCTIONS = re.compile(
    r"os\.(replace|renames?|remove|unlink|rmdir|removedirs|chmod|lchmod|chown"
    r"|mkdir|makedirs|truncate|link|symlink|open|write)"
    r"|tempfile\.\w+"
    r"|shutil\.(copy\w*|move|rmtree|chown)"
)
# Path methods; replace and rename only with one argument, as str.replace
# takes two.
WRITING_METHODS = frozenset(
    {"write_text", "write_bytes", "mkdir", "chmod", "lchmod", "touch", "unlink"}
    | {"rmdir", "symlink_to", "hardlink_to"}
)
OPENERS = {"open": 1, "io.open": 1, "codecs.open": 1, "os.fdopen": 1}


def write_mode(node: ast.Call, position: int) -> bool:
    """Whether an open call's mode writes; a mode that is not a literal counts."""
    keywords = {keyword.arg: keyword.value for keyword in node.keywords}
    mode = keywords.get("mode")
    if mode is None and len(node.args) > position:
        mode = node.args[position]
    if mode is None:
        return False
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return any(flag in mode.value for flag in "wax+")
    return True


def write_primitives(source: str) -> Iterator[tuple[int, str, str]]:
    """Line, scope and name of each call that creates, changes or removes a file."""
    names = bindings(source)
    for scope, _, node, name in calls(source):
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        bound = isinstance(node.func, ast.Attribute) and resolve(node.func, names)
        if name is not None and WRITING_FUNCTIONS.fullmatch(name):
            yield node.lineno, scope, name
        elif name in OPENERS and (name != "open" or "open" not in names):
            if write_mode(node, OPENERS[name]):
                yield node.lineno, scope, f"{name}(write mode)"
        elif method is not None and not bound:
            if method in WRITING_METHODS:
                yield node.lineno, scope, f".{method}"
            elif method in ("replace", "rename") and len(node.args) == 1:
                yield node.lineno, scope, f".{method}"
            elif method == "open" and write_mode(node, 0):
                yield node.lineno, scope, ".open(write mode)"


# Each entry is file:function:primitive. Workbench writes its machine file and
# backup (store.save_machines), its alias state through replace_atomically,
# and the exported aliases and the SSH config's Include line (exports.py).
WRITE_PLACES = frozenset(
    {
        # The SSH folder is created private, and SSH refuses a config file
        # that others may write.
        "exports.py:write_exports:.mkdir",
        "exports.py:write_exports:.chmod",
        "exports.py:add_include:.mkdir",
        "exports.py:add_include:.chmod",
        # The machine file's folder.
        "store.py:save_machines:.mkdir",
        # The atomic replace every write goes through: a temporary file in the
        # target's folder, its mode copied, then os.replace; on failure the
        # temporary file is made writable and removed.
        "store.py:replace_atomically:tempfile.mkstemp",
        "store.py:replace_atomically:os.fdopen(write mode)",
        "store.py:replace_atomically:shutil.copymode",
        "store.py:replace_atomically:os.replace",
        "store.py:replace_atomically:os.chmod",
        "store.py:replace_atomically:os.unlink",
    }
)


def write_violations(sources: dict[str, str]) -> list[str]:
    return [
        f"{place(file, line, scope)}: {name}"
        for file, source in sources.items()
        for line, scope, name in write_primitives(source)
        if f"{file}:{scope}:{name}" not in WRITE_PLACES
    ]


def test_files_are_written_only_where_they_are_today() -> None:
    assert write_violations(read_sources(SRC)) == []


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("import os\nos.replace(a, b)\n", "os.replace"),
        ("from os import replace\nreplace(a, b)\n", "os.replace"),
        ("import os\nos.chmod(p, 0o600)\n", "os.chmod"),
        ("import tempfile\ntempfile.mkstemp()\n", "tempfile.mkstemp"),
        (
            "from tempfile import NamedTemporaryFile\nNamedTemporaryFile()\n",
            "tempfile.NamedTemporaryFile",
        ),
        ("path.write_text('x')\n", ".write_text"),
        ("Path(p).write_bytes(b'x')\n", ".write_bytes"),
        ("path.parent.mkdir()\n", ".mkdir"),
        ("path.replace(target)\n", ".replace"),
        ("open(p, 'w')\n", "open(write mode)"),
        ("open(p, mode='a', encoding='utf-8')\n", "open(write mode)"),
        ("open(p, 'r+b')\n", "open(write mode)"),
        ("open(p, mode)\n", "open(write mode)"),
        ("path.open('wb')\n", ".open(write mode)"),
        ("import os\nos.fdopen(fd, 'w')\n", "os.fdopen(write mode)"),
    ],
)
def test_write_rule_reports_each_primitive(source: str, name: str) -> None:
    assert write_violations({"app.py": source}) == [
        f"app.py:{source.count(chr(10))} in <module>: {name}"
    ]


def test_write_rule_reports_a_primitive_in_another_function_of_store() -> None:
    source = "import os\n\ndef save_machines(a, b):\n    os.replace(a, b)\n"
    assert write_violations({"store.py": source}) == [
        "store.py:4 in save_machines: os.replace"
    ]


def test_write_rule_ignores_reads_and_string_replace() -> None:
    source = "open(p)\nopen(p, 'rb')\npath.open('rb')\ntext.replace('a', 'b')\n"
    assert write_violations({"app.py": source}) == []


# 6. ssh -G -----------------------------------------------------------------

# resolve_alias runs `ssh -G`, which runs the user's Match exec commands, so
# it runs only at startup, on R and for K's alias. Its places today:
RESOLVE_PLACES = frozenset(
    {
        # The status round at startup and on R, with resolve set.
        "app.py:SSHWorkbenchApp._check",
        # The alias review at startup and on R, which looks up missing aliases.
        "app.py:SSHWorkbenchApp._review_aliases",
        # K's lookup of the alias's key target.
        "app.py:SSHWorkbenchApp._resolve_key_target",
        # The checker method the app calls, which wraps the module function.
        "status.py:StatusChecker.resolve_alias",
    }
)


def resolve_alias_violations(sources: dict[str, str]) -> list[str]:
    found = []
    for file, source in sources.items():
        for scope, _, node in scoped(source):
            hit = (
                isinstance(node, ast.Name)
                and node.id == "resolve_alias"
                or isinstance(node, ast.Attribute)
                and node.attr == "resolve_alias"
                or isinstance(node, ast.ImportFrom)
                and "resolve_alias" in [alias.name for alias in node.names]
            )
            if hit and f"{file}:{scope}" not in RESOLVE_PLACES:
                found.append(f"{place(file, node.lineno, scope)}: resolve_alias")
    return found


def test_resolve_alias_is_referenced_only_where_it_is_today() -> None:
    assert resolve_alias_violations(read_sources(SRC)) == []


@pytest.mark.parametrize(
    "source",
    [
        "class SSHWorkbenchApp:\n    def _save(self, m):\n"
        "        self.checker.resolve_alias(m.alias)\n",
        "class SSHWorkbenchApp:\n    def _save(self, m):\n"
        "        run(self.checker.resolve_alias)\n",
        "class SSHWorkbenchApp:\n    def _save(self, m):\n"
        "        from ssh_workbench.status import resolve_alias\n",
    ],
)
def test_resolve_alias_rule_reports_a_new_caller(source: str) -> None:
    assert resolve_alias_violations({"app.py": source}) == [
        "app.py:3 in SSHWorkbenchApp._save: resolve_alias"
    ]


# 7. The key file -----------------------------------------------------------

READERS = ("open", "io.open", "os.open", "os.fdopen", "codecs.open")
# app.py reads one file: the SSH config, to look for Workbench's Include line.
APP_READ_PLACES = frozenset({"app.py:SSHWorkbenchApp._offer_include"})


def file_read_violations(
    file: str, source: str, allowed: frozenset[str] = frozenset()
) -> list[str]:
    """Calls that open or read a file outside the allowed "file:scope" places;
    ssh.py only builds the key's path, and app.py hands it to ssh.py."""
    found = []
    for scope, _, node, name in calls(source):
        if f"{file}:{scope}" in allowed:
            continue
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        if name in READERS or method in ("open", "read_text", "read_bytes"):
            name = name or ast.unparse(node.func)
            found.append(f"{place(file, node.lineno, scope)}: {name}")
    return found


def test_ssh_module_reads_no_file() -> None:
    source = (SRC / "ssh.py").read_text(encoding="utf-8")
    assert file_read_violations("ssh.py", source) == []


def test_app_opens_no_file_but_the_ssh_config() -> None:
    for file in (
        "app.py",
        "details.py",
        "forms.py",
        "keysetup.py",
        "theme.py",
        "widgets.py",
    ):
        source = (SRC / file).read_text(encoding="utf-8")
        assert file_read_violations(file, source, APP_READ_PLACES) == []


def test_read_rule_allows_the_ssh_config_read_only_where_it_is() -> None:
    source = (
        "class SSHWorkbenchApp:\n    def action_connect(self):\n"
        "        Path(key).read_bytes()\n\n"
        "    def _offer_include(self):\n        config.read_bytes()\n"
    )
    assert file_read_violations("app.py", source, APP_READ_PLACES) == [
        "app.py:3 in SSHWorkbenchApp.action_connect: Path(key).read_bytes"
    ]


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("open(key)\n", "open"),
        ("Path(key).read_text()\n", "Path(key).read_text"),
        ("key.read_bytes()\n", "key.read_bytes"),
        ("key.open('rb')\n", "key.open"),
        ("import io\nio.open(key)\n", "io.open"),
        ("import os\nos.open(key, os.O_RDONLY)\n", "os.open"),
    ],
)
def test_read_rule_reports_each_reader(source: str, name: str) -> None:
    line = source.count("\n")
    assert file_read_violations("ssh.py", source) == [
        f"ssh.py:{line} in <module>: {name}"
    ]


# 8. The loader -------------------------------------------------------------

LOADER_FORBIDDEN = ("textual", "subprocess", "socket")


def config_import_violations(source: str) -> list[str]:
    return uses({"config.py": source}, lambda name: names_any(name, LOADER_FORBIDDEN))


def test_loader_imports_no_textual_subprocess_or_socket() -> None:
    source = (SRC / "config.py").read_text(encoding="utf-8")
    assert config_import_violations(source) == []


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("from textual.content import Content\n", "textual.content.Content"),
        ("import textual\n", "textual"),
        ("import subprocess\n", "subprocess"),
        ("from socket import getaddrinfo\n", "socket.getaddrinfo"),
        ("import importlib\nimportlib.import_module('textual.app')\n", "textual.app"),
    ],
)
def test_loader_rule_reports_each_import(source: str, name: str) -> None:
    found = config_import_violations(source)
    assert f"config.py:{source.count(chr(10))} in <module>: {name}" in found


# 9. The command line -------------------------------------------------------


def cli_import_violations(sources: dict[str, str]) -> list[str]:
    return uses(
        sources,
        lambda name: names_any(name, ("ssh_workbench.cli",)),
        frozenset({"__main__.py"}),
    )


def test_only_main_imports_the_command_line() -> None:
    assert cli_import_violations(read_sources(SRC)) == []


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("from ssh_workbench.cli import main\n", "ssh_workbench.cli.main"),
        ("import ssh_workbench.cli\n", "ssh_workbench.cli"),
        ("from ssh_workbench import cli\n", "ssh_workbench.cli"),
        ("from . import cli\n", "ssh_workbench.cli"),
        (
            "from .cli import default_config_path\n",
            "ssh_workbench.cli.default_config_path",
        ),
        (
            "import importlib\nimportlib.import_module('ssh_workbench.cli')\n",
            "ssh_workbench.cli",
        ),
    ],
)
def test_cli_rule_reports_each_import(source: str, name: str) -> None:
    line = source.count("\n")
    assert f"app.py:{line} in <module>: {name}" in cli_import_violations(
        {"app.py": source}
    )
    assert cli_import_violations({"__main__.py": source}) == []


# 10. Private-use characters ------------------------------------------------


def is_private_use(character: str) -> bool:
    code = ord(character)
    return 0xE000 <= code <= 0xF8FF or code >= 0xF0000


def private_use_violations(sources: dict[str, str]) -> list[str]:
    """Private-use characters, written or escaped; they need a special font."""
    found = set()
    for file, text in sources.items():
        for number, line in enumerate(text.splitlines(), 1):
            found |= {(file, number, c) for c in line if is_private_use(c)}
        if file.endswith(".py"):
            for node in ast.walk(parse(text)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    found |= {
                        (file, node.lineno, c) for c in node.value if is_private_use(c)
                    }
    return [f"{file}:{line}: U+{ord(c):04X}" for file, line, c in sorted(found)]


def test_source_has_no_private_use_character() -> None:
    sources = {
        path.relative_to(SRC).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(SRC.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert private_use_violations(sources) == []


@pytest.mark.parametrize(
    ("source", "code"),
    [
        (f"ICON = '{chr(0xF489)} Connect'\n", "U+F489"),
        ("ICON = '\\uf489'\n", "U+F489"),
        ("ICON = '\\U000F0001'\n", "U+F0001"),
        ("ICON = '\\U0010FFFD'\n", "U+10FFFD"),
        (f"ICON = '{chr(0xE000)}'\n", "U+E000"),
    ],
)
def test_private_use_rule_reports_written_and_escaped_characters(
    source: str, code: str
) -> None:
    assert private_use_violations({"app.py": source}) == [f"app.py:1: {code}"]
    assert private_use_violations({"app.tcss": source}) == (
        [f"app.tcss:1: {code}"] if "\\" not in source else []
    )


# 11. Textual's private names -----------------------------------------------

# A private name SSHWorkbenchApp may share with Textual's App, with the reason
# it overrides it on purpose. None does today.
INTENDED_OVERRIDES: dict[str, str] = {}


@functools.cache
def textual_app_names() -> frozenset[str]:
    """Names Textual's App and its bases define, on the class or on self."""
    names = set()
    for cls in textual.app.App.__mro__:
        names |= set(vars(cls))
        if cls.__module__.startswith("textual."):
            for node in ast.walk(ast.parse(inspect.getsource(cls))):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.ctx, ast.Store)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                ):
                    names.add(node.attr)
    return frozenset(names)


def private_names(source: str, class_name: str) -> dict[str, int]:
    """Private names a class defines: methods, class attributes and self
    attributes, each with its first line."""
    tree = parse(source)
    cls = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    found: dict[str, int] = {}
    for statement in cls.body:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            found.setdefault(statement.name, statement.lineno)
        elif isinstance(statement, ast.Assign | ast.AnnAssign):
            targets = (
                statement.targets
                if isinstance(statement, ast.Assign)
                else [statement.target]
            )
            for target in targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, statement.lineno)
    for node in ast.walk(cls):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
        ):
            found.setdefault(node.attr, node.lineno)
    return {
        name: line
        for name, line in found.items()
        if name.startswith("_") and not (name.startswith("__") and name.endswith("__"))
    }


def shadow_violations(source: str, reserved: frozenset[str]) -> list[str]:
    return [
        f"app.py:{line}: {name} is Textual's"
        for name, line in sorted(private_names(source, "SSHWorkbenchApp").items())
        if name in reserved and name not in INTENDED_OVERRIDES
    ]


def test_app_reuses_no_private_name_of_textual() -> None:
    source = (SRC / "app.py").read_text(encoding="utf-8")
    assert shadow_violations(source, textual_app_names()) == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        (
            "class SSHWorkbenchApp(App):\n    def __init__(self):\n"
            "        self._animate = None\n",
            3,
        ),
        ("class SSHWorkbenchApp(App):\n    def _animate(self):\n        pass\n", 2),
        ("class SSHWorkbenchApp(App):\n    _animate = None\n", 2),
    ],
)
def test_shadow_rule_reports_a_textual_private_name(source: str, line: int) -> None:
    assert shadow_violations(source, textual_app_names()) == [
        f"app.py:{line}: _animate is Textual's"
    ]


def test_shadow_rule_accepts_an_intended_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(INTENDED_OVERRIDES, "_animate", "seeded")
    source = "class SSHWorkbenchApp(App):\n    _animate = None\n"
    assert shadow_violations(source, textual_app_names()) == []


# 12. Test hygiene ----------------------------------------------------------

GUARD = "no_external_actions"


def requests_guard(node: ast.AST) -> bool:
    return any(
        isinstance(child, ast.Constant) and child.value == GUARD
        for child in ast.walk(node)
    )


def called_names(node: ast.AST) -> set[str]:
    """The last part of the name of each function called in the code."""
    return {
        getattr(child.func, "attr", getattr(child.func, "id", ""))
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
    }


def parameter_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """A function's parameters: for a test or a fixture, the fixtures it takes."""
    arguments = node.args
    return {
        a.arg for a in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    }


def builds_app(node: ast.AST, builders: frozenset[str]) -> bool:
    """Whether code constructs SSHWorkbenchApp itself, calls a builder or, as a
    test or a fixture, takes a builder fixture."""
    used = called_names(node)
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        used |= parameter_names(node)
    return not used.isdisjoint({"SSHWorkbenchApp", *builders})


def app_builders(source: str, known: frozenset[str] = frozenset()) -> frozenset[str]:
    """Module-level functions that construct SSHWorkbenchApp, directly or
    through one another or a known builder."""
    functions = [
        node
        for node in parse(source).body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    called = {
        function.name: called_names(function) | parameter_names(function)
        for function in functions
    }
    builders = frozenset(known)
    while True:
        targets = {"SSHWorkbenchApp", *builders}
        more = {name for name, names in called.items() if names & targets} - builders
        if not more:
            return builders - known
        builders |= more


def unguarded_app_tests(
    file: str, source: str, shared: frozenset[str] = frozenset()
) -> list[str]:
    """Tests that build the app, through this module's helpers or the shared
    ones too, without no_external_actions in pytestmark or on the test."""
    tree = parse(source)
    builders = app_builders(source, shared) | shared
    for statement in tree.body:
        if (
            isinstance(statement, ast.Assign)
            and "pytestmark" in [ast.unparse(target) for target in statement.targets]
            and requests_guard(statement.value)
        ):
            return []
    found = []
    for scope, _, node in scoped(source):
        if not (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name.startswith("test")
            and (scope == "" or scope.startswith("Test"))
            and builds_app(node, builders)
        ):
            continue
        if GUARD not in parameter_names(node) and not any(
            requests_guard(decorator) for decorator in node.decorator_list
        ):
            found.append(f"{file}:{node.lineno}: {node.name} without {GUARD}")
    return found


def test_tests_that_build_the_app_request_the_guard() -> None:
    tests = ROOT / "tests"
    shared = app_builders((tests / "support.py").read_text(encoding="utf-8"))
    found = [
        item
        for file, source in read_sources(tests, "test_*.py").items()
        for item in unguarded_app_tests(file, source, shared)
    ]
    assert found == []


def test_guard_rule_reports_an_unguarded_test() -> None:
    source = (
        "import pytest\n\n"
        "async def test_a(no_external_actions):\n    SSHWorkbenchApp([])\n\n"
        "@pytest.mark.usefixtures('no_external_actions')\n"
        "async def test_b():\n    SSHWorkbenchApp([])\n\n"
        "async def test_c(no_app_connections):\n    app_module.SSHWorkbenchApp([])\n\n"
        "def make():\n    return SSHWorkbenchApp([])\n\n"
        "def outer():\n    return make()\n\n"
        "class TestD:\n    def test_e(self):\n        outer()\n\n"
        "def test_f():\n    run_shared()\n\n"
        "def test_g():\n    assert parse('x')\n"
    )
    assert unguarded_app_tests("test_x.py", source, frozenset({"run_shared"})) == [
        "test_x.py:10: test_c without no_external_actions",
        "test_x.py:20: test_e without no_external_actions",
        "test_x.py:23: test_f without no_external_actions",
    ]
    guarded = (
        "import pytest\n\n"
        "pytestmark = [pytest.mark.usefixtures('no_external_actions')]\n\n"
        "async def test_c():\n    SSHWorkbenchApp([])\n"
    )
    assert unguarded_app_tests("test_x.py", guarded) == []
    other_mark = guarded.replace("no_external_actions", "no_app_connections")
    assert unguarded_app_tests("test_x.py", other_mark) == [
        "test_x.py:5: test_c without no_external_actions"
    ]


def test_guard_rule_follows_fixtures_that_build_the_app() -> None:
    source = (
        "import pytest\n\n"
        "@pytest.fixture\ndef app():\n    return SSHWorkbenchApp([])\n\n"
        "@pytest.fixture\ndef started(app):\n    return app\n\n"
        "async def test_a(app):\n    assert app\n\n"
        "async def test_b(started):\n    assert started\n\n"
        "async def test_c(app, no_external_actions):\n    assert app\n\n"
        "def test_d(tmp_path):\n    assert tmp_path\n"
    )
    assert unguarded_app_tests("test_x.py", source) == [
        "test_x.py:11: test_a without no_external_actions",
        "test_x.py:14: test_b without no_external_actions",
    ]


def test_guard_rule_follows_shared_builders() -> None:
    support = (
        "def run_app():\n    return start()\n\ndef start():\n    SSHWorkbenchApp()\n"
    )
    assert app_builders(support) == frozenset({"run_app", "start"})


# The longest sleep that still counts as one step of a poll, in seconds.
POLL_STEP = 0.05


def short_delay(node: ast.Call) -> bool:
    """A single literal delay of at most POLL_STEP seconds."""
    arguments = [*node.args, *[keyword.value for keyword in node.keywords]]
    return (
        len(arguments) == 1
        and isinstance(arguments[0], ast.Constant)
        and type(arguments[0].value) in (int, float)
        and 0 <= arguments[0].value <= POLL_STEP
    )


# Calls that read a clock or a size. A loop test made only of these ends when
# time has passed or a count is reached, not when something happens.
CLOCKS_AND_SIZES = ("len", "monotonic", "now", "perf_counter", "time")


def waits_on_a_call(test: ast.expr) -> bool:
    """The loop test calls something other than a clock or len. A call that
    gets the clock, such as asyncio.get_running_loop() before .time(), is part
    of reading it."""
    calls = [node for node in ast.walk(test) if isinstance(node, ast.Call)]
    clocks = [
        node
        for node in calls
        if ast.unparse(node.func).rsplit(".", 1)[-1] in CLOCKS_AND_SIZES
    ]
    reading = {id(part) for clock in clocks for part in ast.walk(clock.func)}
    return any(node not in clocks and id(node) not in reading for node in calls)


def polling_steps(source: str) -> set[tuple[int, int]]:
    """Calls that are one short step of a wait for something that can change:
    a statement of their own directly in the body of a while loop whose test
    calls something other than a clock or len, with a short literal delay. Any
    other sleep in a loop, a counted one, one that only a deadline ends or one
    whose test cannot change, is a fixed pause."""
    steps = set()
    for loop in ast.walk(parse(source)):
        if not isinstance(loop, ast.While) or not waits_on_a_call(loop.test):
            continue
        for statement in loop.body:
            node = statement.value if isinstance(statement, ast.Expr) else None
            if isinstance(node, ast.Await):
                node = node.value
            if isinstance(node, ast.Call) and short_delay(node):
                steps.add((node.lineno, node.col_offset))
    return steps


def fixed_wait_violations(file: str, source: str) -> list[str]:
    """Fixed pauses: time.sleep, asyncio.sleep with a delay, pilot.pause with one."""
    found = []
    polled = polling_steps(source)
    for scope, _, node, name in calls(source):
        where = place(file, node.lineno, scope)
        arguments = [*node.args, *[keyword.value for keyword in node.keywords]]
        if name in ("time.sleep", "asyncio.sleep") and (
            (node.lineno, node.col_offset) in polled
        ):
            continue
        if name == "time.sleep":
            found.append(f"{where}: {ast.unparse(node)}")
        elif name == "asyncio.sleep" and not (
            len(arguments) == 1
            and isinstance(arguments[0], ast.Constant)
            and arguments[0].value == 0
        ):
            found.append(f"{where}: {ast.unparse(node)}")
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "pause"
            and "pilot" in ast.unparse(node.func.value).lower()
            and arguments
        ):
            found.append(f"{where}: {ast.unparse(node)}")
    return found


def test_tests_wait_for_conditions_not_for_time() -> None:
    found = [
        item
        for file, source in read_sources(ROOT / "tests").items()
        for item in fixed_wait_violations(file, source)
    ]
    assert found == []


@pytest.mark.parametrize(
    ("source", "call"),
    [
        ("import time\ntime.sleep(0.1)\n", "time.sleep(0.1)"),
        ("from time import sleep\nsleep(1)\n", "sleep(1)"),
        ("import asyncio\nasyncio.sleep(0.5)\n", "asyncio.sleep(0.5)"),
        ("import asyncio\nasyncio.sleep(delay)\n", "asyncio.sleep(delay)"),
        ("from asyncio import sleep\nsleep(delay=1)\n", "sleep(delay=1)"),
        ("pilot.pause(0.5)\n", "pilot.pause(0.5)"),
        ("pilot.pause(delay=0.1)\n", "pilot.pause(delay=0.1)"),
        ("self.pilot.pause(1)\n", "self.pilot.pause(1)"),
    ],
)
def test_wait_rule_reports_each_fixed_pause(source: str, call: str) -> None:
    line = source.count("\n")
    assert fixed_wait_violations("test_x.py", source) == [
        f"test_x.py:{line} in <module>: {call}"
    ]


def test_wait_rule_accepts_yielding_and_bare_pauses() -> None:
    source = "import asyncio\nasyncio.sleep(0)\npilot.pause()\n"
    assert fixed_wait_violations("test_x.py", source) == []


def test_wait_rule_accepts_a_sleep_that_polls_a_condition() -> None:
    source = "import time\nwhile not done():\n    time.sleep(0.01)\n"
    assert fixed_wait_violations("test_x.py", source) == []


@pytest.mark.parametrize(
    "source",
    [
        "import asyncio\n\nasync def f():\n"
        "    while not ready.is_set():\n        await asyncio.sleep(0.05)\n",
        "import time\nwhile not path.exists() and time.monotonic() < end:\n"
        "    time.sleep(0.01)\n",
        "from asyncio import sleep\n\nasync def f():\n"
        "    while not done():\n        await sleep(0)\n",
        # A deadline beside the condition, read from datetime or the loop.
        "import time\nfrom datetime import datetime\n"
        "while not path.exists() and datetime.now() < end:\n    time.sleep(0.01)\n",
        "import asyncio\n\nasync def f():\n"
        "    while not ready.is_set() and asyncio.get_running_loop().time() < end:\n"
        "        await asyncio.sleep(0.05)\n",
    ],
)
def test_wait_rule_accepts_a_short_step_of_a_wait_for_a_call(source: str) -> None:
    assert fixed_wait_violations("test_x.py", source) == []


@pytest.mark.parametrize(
    ("source", "where"),
    [
        # A counted loop: its test calls nothing, so it is a fixed pause.
        (
            "import time\nn = 0\nwhile n < 3:\n    n += 1\n    time.sleep(1)\n",
            "test_x.py:5 in <module>: time.sleep(1)",
        ),
        (
            "import asyncio\n\nasync def f():\n"
            "    while not False:\n        await asyncio.sleep(2)\n",
            "test_x.py:5 in f: asyncio.sleep(2)",
        ),
        (
            "import time\nwhile n < 3:\n    time.sleep(0.01)\n",
            "test_x.py:3 in <module>: time.sleep(0.01)",
        ),
        # Too long a step, a delay that is not a literal, a sleep not directly
        # in the loop.
        (
            "import time\nwhile not done():\n    time.sleep(1)\n",
            "test_x.py:3 in <module>: time.sleep(1)",
        ),
        (
            "import time\nwhile not done():\n    time.sleep(0.06)\n",
            "test_x.py:3 in <module>: time.sleep(0.06)",
        ),
        (
            "import time\nwhile not done():\n    time.sleep(step)\n",
            "test_x.py:3 in <module>: time.sleep(step)",
        ),
        (
            "import time\nwhile not done():\n    if late():\n"
            "        time.sleep(0.01)\n",
            "test_x.py:4 in <module>: time.sleep(0.01)",
        ),
        # A loop that only a clock or a size ends: time passing, or a count.
        (
            "import time\nwhile time.monotonic() < end:\n    time.sleep(0.01)\n",
            "test_x.py:3 in <module>: time.sleep(0.01)",
        ),
        (
            "import asyncio\n\nasync def f():\n"
            "    while loop.time() < end:\n        await asyncio.sleep(0.05)\n",
            "test_x.py:5 in f: asyncio.sleep(0.05)",
        ),
        (
            "import time\nwhile n < len(xs):\n    n += 1\n    time.sleep(0.05)\n",
            "test_x.py:4 in <module>: time.sleep(0.05)",
        ),
        # The same, read from datetime, or from the loop a call gets.
        (
            "import time\nfrom datetime import datetime\n"
            "while datetime.now() < end:\n    time.sleep(0.01)\n",
            "test_x.py:4 in <module>: time.sleep(0.01)",
        ),
        (
            "import asyncio\n\nasync def f():\n"
            "    while asyncio.get_running_loop().time() < end:\n"
            "        await asyncio.sleep(0.05)\n",
            "test_x.py:5 in f: asyncio.sleep(0.05)",
        ),
    ],
)
def test_wait_rule_reports_a_sleep_that_is_not_a_short_poll(
    source: str, where: str
) -> None:
    assert fixed_wait_violations("test_x.py", source) == [where]


@pytest.mark.parametrize(
    "loop", ["while True:", "while 1:", "for _ in range(3):"], ids=str
)
def test_wait_rule_reports_a_sleep_in_a_loop_without_a_condition(loop: str) -> None:
    source = f"import time\n{loop}\n    time.sleep(0.01)\n"
    assert fixed_wait_violations("test_x.py", source) == [
        "test_x.py:3 in <module>: time.sleep(0.01)"
    ]
