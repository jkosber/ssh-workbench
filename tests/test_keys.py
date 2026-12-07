"""Public keys, new key names and the fixed install commands; fictional keys only.

The keys here are built from fixed bytes: they have the OpenSSH public format
and no private half. The install commands run only against temporary folders.
"""

import base64
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from ssh_workbench import keys
from ssh_workbench.keys import (
    KEY_TYPES,
    KeySetupError,
    PublicKey,
    identity_paths,
    key_setting,
    keygen_arguments,
    new_key_path,
    parse_public_key,
    posix_install_command,
    public_key_files,
    read_public_key,
    windows_install_command,
)


def blob(key_type: str, payload: bytes = b"\x01" * 32) -> str:
    """Base64 in the OpenSSH layout: a length-prefixed type, then key data."""
    data = (
        struct.pack(">I", len(key_type))
        + key_type.encode()
        + struct.pack(">I", len(payload))
        + payload
    )
    return base64.b64encode(data).decode()


ED_BLOB = blob("ssh-ed25519")
ED_LINE = f"ssh-ed25519 {ED_BLOB} dev@workstation"
ED_KEY = PublicKey("ssh-ed25519", ED_BLOB, "dev@workstation")


def test_a_public_key_line_parses() -> None:
    assert parse_public_key(ED_LINE + "\n") == ED_KEY
    assert parse_public_key(ED_LINE + "\r\n") == ED_KEY
    assert parse_public_key(ED_LINE) == ED_KEY
    assert ED_KEY.line == ED_LINE


@pytest.mark.parametrize("key_type", sorted(KEY_TYPES))
def test_every_known_key_type_parses(key_type: str) -> None:
    assert parse_public_key(f"{key_type} {blob(key_type)}") == PublicKey(
        key_type, blob(key_type), None
    )


def test_known_key_types() -> None:
    assert KEY_TYPES == {
        "ssh-ed25519",
        "ecdsa-sha2-nistp256",
        "ecdsa-sha2-nistp384",
        "ecdsa-sha2-nistp521",
        "ssh-rsa",
        "sk-ssh-ed25519@openssh.com",
        "sk-ecdsa-sha2-nistp256@openssh.com",
    }


@pytest.mark.parametrize(
    "text",
    [
        "",
        "ssh-ed25519",
        f"ssh-ed25519 {ED_BLOB} one\nssh-ed25519 {ED_BLOB} two",
        f"{ED_LINE}\n\n",
        f"ssh-dss {blob('ssh-dss')}",
        f"ssh-ed25519 {blob('ssh-rsa')}",
        f"ssh-ed25519 {ED_BLOB[:-4]}",
        f"ssh-ed25519 {ED_BLOB}$x",
        f"ssh-ed25519\t{ED_BLOB}",
        f"ssh-ed25519  {ED_BLOB}",
        f" ssh-ed25519 {ED_BLOB}",
        f"ssh-ed25519 {ED_BLOB}\0",
        "ssh-ed25519 AAAA",
        f'from="192.0.2.1" ssh-ed25519 {ED_BLOB}',
        f"ssh-ed25519 {blob('ssh-ed25519', b'\x01' * 16_384)}",
    ],
)
def test_anything_else_is_not_a_public_key(text: str) -> None:
    assert parse_public_key(text) is None


@pytest.mark.parametrize(
    "comment",
    [
        "dev@host; rm -rf ~",
        '"quoted"',
        "$(whoami)",
        "it's",
        "DOMAIN\\dev",
        "café",
        "trailing ",
        "x" * 101,
    ],
)
def test_an_unsafe_comment_is_dropped(comment: str) -> None:
    assert parse_public_key(f"ssh-ed25519 {ED_BLOB} {comment}") == PublicKey(
        "ssh-ed25519", ED_BLOB, None
    )


def test_a_safe_comment_with_spaces_is_kept() -> None:
    line = f"ssh-ed25519 {ED_BLOB} dev@work station-2 key.v1+old_x"
    assert parse_public_key(line) == PublicKey(
        "ssh-ed25519", ED_BLOB, "dev@work station-2 key.v1+old_x"
    )


def test_read_public_key(tmp_path: Path) -> None:
    good = tmp_path / "id_good.pub"
    good.write_bytes((ED_LINE + "\n").encode())
    assert read_public_key(good) == ED_KEY

    for name, data in (
        ("id_two.pub", (ED_LINE + "\n" + ED_LINE + "\n").encode()),
        ("id_big.pub", b" " * 16_385),
        ("id_bytes.pub", b"\xff\xfe"),
    ):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(KeySetupError) as caught:
            read_public_key(tmp_path / name)
        assert str(caught.value) == (
            f"{name} is not a single valid OpenSSH public key; nothing was installed."
        )

    with pytest.raises(KeySetupError) as caught:
        read_public_key(tmp_path / "id_missing.pub")
    assert str(caught.value) == "Could not read id_missing.pub; nothing was installed."


def test_public_key_files_are_valid_pub_files_by_name(tmp_path: Path) -> None:
    folder = tmp_path / ".ssh"
    folder.mkdir()
    (folder / "id_b.pub").write_text(ED_LINE + "\n", encoding="ascii")
    (folder / "id_a.pub").write_text(ED_LINE + "\n", encoding="ascii")
    (folder / "id_bad.pub").write_text("not a key\n", encoding="ascii")
    (folder / "id_c").write_text("private half, never read\n", encoding="ascii")
    (folder / "config").write_text("Host x\n", encoding="ascii")
    (folder / "dir.pub").mkdir()

    assert public_key_files(folder) == [folder / "id_a.pub", folder / "id_b.pub"]
    assert public_key_files(tmp_path / "missing") == []


def test_new_key_path_is_named_for_the_machine(tmp_path: Path) -> None:
    assert new_key_path(tmp_path, "agent-box") == tmp_path / "id_ed25519_agent_box"


def test_keygen_arguments(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(keys, "find_ssh_keygen", lambda: "/usr/bin/ssh-keygen")
    path = tmp_path / "id_ed25519_agent_box"

    assert keygen_arguments(path, "agent-box") == [
        "/usr/bin/ssh-keygen",
        "-t",
        "ed25519",
        "-f",
        str(path),
        "-C",
        "ssh-workbench-agent-box",
    ]
    with pytest.raises(KeySetupError):
        keygen_arguments(path, "-oProxyCommand=x")


def test_key_setting(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert key_setting(home / ".ssh" / "id_box", home) == "~/.ssh/id_box"
    assert key_setting(tmp_path / "ssh" / "id_box", None) == str(
        tmp_path / "ssh" / "id_box"
    )
    assert key_setting(tmp_path / "keys" / "id_box", home) == str(
        tmp_path / "keys" / "id_box"
    )
    with pytest.raises(KeySetupError) as caught:
        key_setting(tmp_path / "keys" / "id_%h", None)
    assert str(caught.value) == (
        "Workbench can't save this key's path in the machine file."
    )


def test_identity_paths_reads_a_pub_file_as_its_key(tmp_path: Path) -> None:
    # OpenSSH uses a named public key to pick the agent's private key.
    folder = tmp_path / "home" / ".ssh"

    assert identity_paths(
        ["~/.ssh/id_op.pub", "~/.ssh/id_op", "~/.ssh/id_lab.pub"], folder
    ) == [folder / "id_op", folder / "id_lab"]


def test_identity_paths_skips_names_that_cannot_hold_a_key(tmp_path: Path) -> None:
    # ".pub" alone has no suffix, and a folder's root has no name; neither
    # names a key, and both used to raise from Path.with_name.
    folder = tmp_path / "home" / ".ssh"

    assert identity_paths(
        ["~/.ssh/.pub", tmp_path.anchor, "~/.ssh/id_x.pub.pub"], folder
    ) == [folder / ".pub", folder / "id_x.pub"]


def test_identity_paths(tmp_path: Path) -> None:
    folder = tmp_path / "home" / ".ssh"
    absolute = tmp_path / "keys" / "id_abs"

    assert identity_paths(
        [
            "~/.ssh/id_lab",
            "~\\keys\\id_win",
            str(absolute),
            "relative/id_rel",
            "~/.ssh/id_%h",
            "${HOME}/.ssh/id_env",
            "~/.ssh/id_lab",
        ],
        folder,
    ) == [
        tmp_path / "home" / ".ssh" / "id_lab",
        tmp_path / "home" / "keys" / "id_win",
        absolute,
    ]


def test_posix_install_command_text() -> None:
    assert posix_install_command(ED_KEY) == (
        "exec sh -c '"
        'umask 077 && mkdir -p "$HOME/.ssh" && f="$HOME/.ssh/authorized_keys"'
        ' && touch "$f" && chmod 700 "$HOME/.ssh" && chmod 600 "$f"'
        ' && if LC_ALL=C grep -v "^[[:space:]]*#" "$f"'
        f' | LC_ALL=C grep -qF "{ED_BLOB}";'
        ' then echo "SSH Workbench: the key was already installed.";'
        ' else { if [ -s "$f" ] && [ $(tail -c 1 "$f" | wc -l) -eq 0 ]; then echo; fi;'
        f' echo "{ED_LINE}"; }} >> "$f"'
        ' && echo "SSH Workbench: key installed."; fi'
        "'"
    )


def posix_shell() -> str:
    found = shutil.which("sh")
    if found is None and os.name == "nt":
        git_shell = Path(os.environ.get("ProgramFiles", "C:\\Program Files"))
        git_shell = git_shell / "Git" / "bin" / "sh.exe"
        found = str(git_shell) if git_shell.is_file() else None
    assert found is not None, "A POSIX sh is needed to run the install command"
    return found


def install_with_sh(home: Path, key: PublicKey, **env: str) -> str:
    result = subprocess.run(
        [posix_shell(), "-c", posix_install_command(key)],
        env={**os.environ, "HOME": home.as_posix(), **env},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_posix_install_adds_the_key_once(tmp_path: Path) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"

    assert install_with_sh(tmp_path, ED_KEY) == "SSH Workbench: key installed.\n"
    assert install_with_sh(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )

    assert keys_file.read_bytes() == (ED_LINE + "\n").encode()
    if os.name == "posix":
        assert keys_file.parent.stat().st_mode & 0o777 == 0o700
        assert keys_file.stat().st_mode & 0o777 == 0o600


def test_posix_install_keeps_existing_lines_whole(tmp_path: Path) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    other = f"ssh-ed25519 {blob('ssh-ed25519', b'\x02' * 32)} other"
    keys_file.write_bytes(other.encode())

    install_with_sh(tmp_path, ED_KEY)

    assert keys_file.read_bytes() == f"{other}\n{ED_LINE}\n".encode()


def test_posix_install_starts_a_new_line_after_a_final_nul_byte(tmp_path: Path) -> None:
    # The shell drops a NUL byte from "$(tail -c 1 ...)", which read as a newline.
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    keys_file.write_bytes(b"\0")

    assert install_with_sh(tmp_path, ED_KEY) == "SSH Workbench: key installed.\n"
    assert keys_file.read_bytes() == b"\0\n" + f"{ED_LINE}\n".encode()


def test_posix_install_finds_the_key_behind_options(tmp_path: Path) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = f'from="192.0.2.0/24" ssh-ed25519 {ED_BLOB} old comment\n'
    keys_file.write_bytes(existing.encode())

    assert install_with_sh(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing.encode()


COMMENTED = (
    f"# ssh-ed25519 {ED_BLOB} old",
    f"  # ssh-ed25519 {ED_BLOB} old",
    f"\t#ssh-ed25519 {ED_BLOB}",
)


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("line", COMMENTED)
def test_posix_install_ignores_a_commented_out_copy(
    tmp_path: Path, line: str, ending: str
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    keys_file.write_bytes((line + ending).encode())

    assert install_with_sh(tmp_path, ED_KEY) == "SSH Workbench: key installed.\n"
    assert keys_file.read_bytes() == f"{line}{ending}{ED_LINE}\n".encode()


def both_copies(commented_first: bool, ending: str) -> bytes:
    lines = [f"# ssh-ed25519 {ED_BLOB} old", ED_LINE]
    if not commented_first:
        lines.reverse()
    return "".join(line + ending for line in lines).encode()


@pytest.mark.parametrize("commented_first", [True, False])
def test_posix_install_counts_an_active_copy_beside_a_commented_one(
    tmp_path: Path, commented_first: bool
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = both_copies(commented_first, "\n")
    keys_file.write_bytes(existing)

    assert install_with_sh(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing


def test_posix_install_finds_a_key_whose_comment_is_not_utf8(tmp_path: Path) -> None:
    # In a UTF-8 locale, GNU grep drops lines with invalid bytes from its output.
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = f"ssh-ed25519 {ED_BLOB} jos".encode() + b"\xe9@host\n"
    keys_file.write_bytes(existing)

    assert install_with_sh(tmp_path, ED_KEY, LC_ALL="C.UTF-8") == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing


def test_posix_install_counts_a_key_whose_options_hold_a_hash(
    tmp_path: Path,
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = f'command="echo #" ssh-ed25519 {ED_BLOB} c\n'
    keys_file.write_bytes(existing.encode())

    assert install_with_sh(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing.encode()


CHECK_SHELLS = Path(__file__).resolve().parents[1] / "scripts" / "check_shells.py"


def shell_check(*shells: str) -> subprocess.CompletedProcess[str]:
    """The script check_shells.py prints, run by this computer's POSIX sh."""
    script = subprocess.run(
        [sys.executable, str(CHECK_SHELLS), "--shells", *shells],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout
    return subprocess.run(
        [posix_shell(), "-s"],
        input=script,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_shell_check_passes_from_sh() -> None:
    result = shell_check("sh")

    assert (result.stdout, result.returncode) == ("sh: PASS\n", 0), result.stderr


def test_shell_check_prints_lf_line_ends() -> None:
    # It is piped to sh on another machine, which reads "do\r" as a word.
    script = subprocess.run(
        [sys.executable, str(CHECK_SHELLS)],
        capture_output=True,
        timeout=60,
        check=True,
    ).stdout

    assert script.endswith(b'\nexit "$failed"\n')
    assert b"\r" not in script


def test_shell_check_reports_a_missing_shell() -> None:
    result = shell_check("sh", "no-such-shell-for-workbench")

    assert (result.stdout, result.returncode) == (
        "sh: PASS\nno-such-shell-for-workbench: not installed\n",
        1,
    ), result.stderr


PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "


def windows_script(key: PublicKey) -> str:
    command = windows_install_command(key)
    assert command.startswith(PREFIX)
    return base64.b64decode(command.removeprefix(PREFIX)).decode("utf-16-le")


def test_windows_install_script_holds_the_key_once() -> None:
    script = windows_script(ED_KEY)

    assert script.startswith("$ErrorActionPreference = 'Stop'\n")
    assert script.count(ED_LINE) == 1
    assert f"$key = '{ED_LINE}'\n" in script
    for fact in (
        "'S-1-5-32-544'",
        "'S-1-5-18'",
        "'administrators_authorized_keys'",
        "$env:ProgramData",
        "$env:USERPROFILE",
        "SetAccessRuleProtection($true, $false)",
        "Set-Acl",
        "-SimpleMatch",
        "SSH Workbench: key installed.",
        "SSH Workbench: the key was already installed.",
    ):
        assert fact in script, fact


def test_windows_install_script_hides_progress() -> None:
    # Set-Acl prints "Preparing modules for first use." as a CLIXML progress
    # record when the module cache is rebuilt; it lands in the terminal.
    assert windows_script(ED_KEY).splitlines()[1] == (
        "$ProgressPreference = 'SilentlyContinue'"
    )


def test_windows_install_script_parses(tmp_path: Path) -> None:
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell is not None, "PowerShell is needed to parse the Windows script"
    script = tmp_path / "install.ps1"
    script.write_text(windows_script(ED_KEY), encoding="utf-8-sig")
    checker = tmp_path / "check.ps1"
    checker.write_text(
        "param($Path)\n"
        "$errors = $null\n"
        "$null = [System.Management.Automation.Language.Parser]::ParseFile("
        "$Path, [ref]$null, [ref]$errors)\n"
        "$errors.Count\n",
        encoding="utf-8-sig",
    )

    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(checker),
            str(script),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert (result.returncode, result.stdout.strip()) == (0, "0"), result.stderr


def test_windows_command_fits_cmd_with_a_large_rsa_key() -> None:
    rsa = PublicKey("ssh-rsa", blob("ssh-rsa", b"\x01" * 535), "dev@workstation")

    assert len(windows_install_command(rsa)) < 8191


def test_windows_command_fits_cmd_with_a_6144_bit_rsa_key_and_a_comment() -> None:
    # 0.2.0 fit this key with a comment of up to about 100 characters.
    rsa = PublicKey("ssh-rsa", blob("ssh-rsa", b"\x01" * 780), "c" * 40)

    assert len(windows_install_command(rsa)) < 8191


# Windows sshd runs `"c:\windows\system32\cmd.exe" /c "<command>"`, and
# cmd.exe takes a command line of at most 8191 characters.
CMD_BUDGET = 8191 - len('"c:\\windows\\system32\\cmd.exe" /c ""')
TOO_LARGE = (
    "This key is too large for the Windows install command, which cmd.exe "
    "limits to 8191 characters. Use an Ed25519 key or an RSA key of up to "
    "4096 bits; nothing was installed."
)


def test_windows_command_is_refused_only_past_what_cmd_accepts() -> None:
    lengths: list[int] = []
    refused: list[int] = []
    for size in range(101):
        rsa = PublicKey("ssh-rsa", blob("ssh-rsa", b"\x01" * 770), "c" * size or None)
        try:
            lengths.append(len(windows_install_command(rsa)))
        except KeySetupError as error:
            assert str(error) == TOO_LARGE
            refused.append(size)

    assert lengths and refused
    assert refused == list(range(refused[0], 101))
    # Each comment character adds 0 or 4 characters to the command.
    assert CMD_BUDGET - 3 <= max(lengths) <= CMD_BUDGET


def run_windows_script(
    home: Path,
    key: PublicKey,
    admin: bool = False,
    replace: tuple[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the Windows script with USERPROFILE and ProgramData in `home`.

    The administrator detection is replaced. The administrator branch would
    change a real file's ACL, so it runs only with its ACL step replaced
    through `replace`, one exact line and its substitute, and with its file
    named inside `home` rather than found through ProgramData. Output is
    captured, as under sshd without a terminal.
    """
    script = windows_script(key)
    lines = script.splitlines(keepends=True)
    detect = [line for line in lines if line.startswith(("$me = ", "$admin = "))]
    assert len(detect) == 2
    for line in detect:
        script = script.replace(line, "")
    script = f"$admin = ${str(admin).lower()}\n" + script
    if admin:
        assert replace is not None, "the administrator branch needs its ACL replaced"
        found = "  $file = Join-Path (Join-Path $env:ProgramData 'ssh') "
        found += "'administrators_authorized_keys'\n"
        assert script.count(found) == 1
        target = home / "ssh" / "administrators_authorized_keys"
        script = script.replace(found, f"  $file = '{target}'\n")
    if replace is not None:
        old, new = replace
        assert script.count(f"{old}\n") == 1, old
        script = script.replace(f"{old}\n", f"{new}\n")
    # Windows targets run Windows PowerShell 5.1; elsewhere pwsh runs the script.
    shell = shutil.which("powershell") or shutil.which("pwsh")
    assert shell is not None, "PowerShell is needed to run the Windows script"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={**os.environ, "USERPROFILE": str(home), "ProgramData": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def install_with_powershell(home: Path, key: PublicKey) -> str:
    result = run_windows_script(home, key)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_windows_install_error_reaches_the_terminal_as_plain_text(
    tmp_path: Path,
) -> None:
    # A folder where the key file belongs makes reading it fail. Windows
    # PowerShell writes an uncaught error to redirected output as CLIXML.
    (tmp_path / ".ssh" / "authorized_keys").mkdir(parents=True)

    result = run_windows_script(tmp_path, ED_KEY)

    assert result.returncode == 1
    assert result.stderr == ""
    assert result.stdout.startswith(
        "SSH Workbench: the install stopped with an error: "
    ), result.stdout
    assert result.stdout.count("\n") == 1
    assert "CLIXML" not in result.stdout


def test_windows_admin_install_reports_only_the_error_when_its_acl_fails(
    tmp_path: Path,
) -> None:
    # sshd ignores the administrator file unless its ACL is set, so a key
    # appended before a failed ACL step is not installed.
    (tmp_path / "ssh").mkdir()

    result = run_windows_script(
        tmp_path,
        ED_KEY,
        admin=True,
        replace=(
            "  $acl = New-Object Security.AccessControl.FileSecurity",
            "  throw 'fictional ACL failure'",
        ),
    )

    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout == (
        "SSH Workbench: the install stopped with an error: fictional ACL failure\n"
    )
    keys_file = tmp_path / "ssh" / "administrators_authorized_keys"
    assert keys_file.read_bytes() == (ED_LINE + "\r\n").encode()


def test_windows_install_error_with_line_breaks_prints_one_line(
    tmp_path: Path,
) -> None:
    result = run_windows_script(
        tmp_path,
        ED_KEY,
        replace=("$found = $false", 'throw "first line`nsecond line"'),
    )

    assert (result.returncode, result.stderr) == (1, "")
    assert result.stdout == (
        "SSH Workbench: the install stopped with an error: first line second line\n"
    )


def test_windows_install_script_has_no_comment_lines() -> None:
    # Every character counts against cmd.exe's limit; a comment would refuse
    # keys that fit today.
    lines = windows_script(ED_KEY).splitlines()

    assert [line for line in lines if line.lstrip().startswith("#")] == []


def test_windows_install_adds_the_key_once_for_a_standard_user(
    tmp_path: Path,
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"

    assert install_with_powershell(tmp_path, ED_KEY) == (
        "SSH Workbench: key installed.\n"
    )
    assert install_with_powershell(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )

    assert keys_file.read_bytes() == (ED_LINE + "\r\n").encode()


def test_windows_install_keeps_existing_lines_whole(tmp_path: Path) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    keys_file.write_bytes(b"other")

    install_with_powershell(tmp_path, ED_KEY)

    assert keys_file.read_bytes() == f"other\r\n{ED_LINE}\r\n".encode()


@pytest.mark.parametrize("line", COMMENTED)
def test_windows_install_ignores_a_commented_out_copy(
    tmp_path: Path, line: str
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    keys_file.write_bytes(f"{line}\r\n".encode())

    assert install_with_powershell(tmp_path, ED_KEY) == (
        "SSH Workbench: key installed.\n"
    )
    assert keys_file.read_bytes() == f"{line}\r\n{ED_LINE}\r\n".encode()


@pytest.mark.parametrize("commented_first", [True, False])
def test_windows_install_counts_an_active_copy_beside_a_commented_one(
    tmp_path: Path, commented_first: bool
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = both_copies(commented_first, "\r\n")
    keys_file.write_bytes(existing)

    assert install_with_powershell(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing


def test_windows_install_counts_a_key_whose_options_hold_a_hash(
    tmp_path: Path,
) -> None:
    keys_file = tmp_path / ".ssh" / "authorized_keys"
    keys_file.parent.mkdir()
    existing = f'command="echo #" ssh-ed25519 {ED_BLOB} c\r\n'
    keys_file.write_bytes(existing.encode())

    assert install_with_powershell(tmp_path, ED_KEY) == (
        "SSH Workbench: the key was already installed.\n"
    )
    assert keys_file.read_bytes() == existing.encode()
