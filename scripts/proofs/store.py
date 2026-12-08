"""Exhaustive check of save_machines over every permission mode of the machine file.

Run from the repository root:
    uv run --locked --with crosshair-tool --with z3-solver \
        python scripts/proofs/store.py
Prints one line per invariant and exits 1 if one is refuted. Fictional data in
temporary folders only. POSIX only: Windows keeps just a read-only flag.
"""

import os
import stat
import sys
import tempfile
from pathlib import Path

from ssh_workbench.config import Machine, format_machines, read_machine_text
from ssh_workbench.store import SaveError, backup_path, save_machines

MACHINES = [Machine("mint", "Mint", alias="mint-host")]
ORIGINAL = b"# Hand-written notes\nschema_version = 2\nmachines = []\n"
OWNER_READ_WRITE = stat.S_IRUSR | stat.S_IWUSR


def check_mode(mode: int) -> str | None:
    """None when the outcome for this mode is the promised one, else why not."""
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root)
        path = folder / "machines.toml"
        path.write_bytes(ORIGINAL)
        loaded = read_machine_text(path)
        path.chmod(mode)
        try:
            text = save_machines(path, MACHINES, loaded)
            outcome = None
        except SaveError as error:
            outcome = str(error)
        finally:
            names = sorted(p.name for p in folder.iterdir())
            file_mode = stat.S_IMODE(path.stat().st_mode)
            path.chmod(OWNER_READ_WRITE)
        if mode & OWNER_READ_WRITE == OWNER_READ_WRITE:
            if outcome is not None:
                return f"refused: {outcome}"
            backup = backup_path(path)
            if names != ["machines.toml", "machines.toml.bak"]:
                return f"names {names}"
            if path.read_bytes() != text.encode() or text != format_machines(MACHINES):
                return "new bytes differ"
            if backup.read_bytes() != ORIGINAL:
                return "backup bytes differ"
            if file_mode != mode:
                return f"mode {oct(file_mode)}"
            if stat.S_IMODE(backup.stat().st_mode) != 0o600:
                return f"backup mode {oct(stat.S_IMODE(backup.stat().st_mode))}"
            return None
        if outcome != "Could not save the machine file: permission denied.":
            return f"outcome {outcome!r}"
        if names != ["machines.toml"] or path.read_bytes() != ORIGINAL:
            return f"folder changed: {names}"
        if file_mode != mode:
            return f"mode changed to {oct(file_mode)}"
        return None


def main() -> int:
    if os.name != "posix" or os.geteuid() == 0:
        print("SKIPPED store-file-mode: needs POSIX and a non-root user")
        return 0
    failures = {mode: why for mode in range(0o1000) if (why := check_mode(mode))}
    scope = (
        f"all {len(range(0o1000))} modes 0o000-0o777 of an existing file, "
        "non-root POSIX user"
    )
    if failures:
        first = sorted(failures.items())[:5]
        print(f"REFUTED store-file-mode: {len(failures)} modes, first {first}; {scope}")
        return 1
    print(
        "PROVED store-file-mode: owner rw saves, keeps the mode, backup 0o600; "
        f"otherwise permission denied, nothing written; {scope}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
