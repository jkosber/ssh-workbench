"""Exhaustive and counterexample checks of sshconfig.host_names.

Run from the repository root:
    uv run --locked --with crosshair-tool --with z3-solver \
        python scripts/proofs/sshconfig.py
Prints one line per invariant and exits 1 if one is refuted. Fictional SSH
folders in temporary directories only.
"""

import itertools
import sys
import tempfile
from pathlib import Path

from ssh_workbench.config import is_valid_ssh_alias
from ssh_workbench.sshconfig import host_names

# Letters, an option dash, pattern and quote characters, a comment mark, "=",
# a dot, a non-ASCII letter, an underscore, space, tab and NUL.
ALPHABET = 'a-*!?"#=.é_ \t\x00'
LENGTH = 5
CHUNK = 60_000


def host_words_give_only_aliases() -> tuple[bool, str]:
    words = [
        "".join(letters)
        for length in range(LENGTH + 1)
        for letters in itertools.product(ALPHABET, repeat=length)
    ]
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / ".ssh"
        folder.mkdir()
        chunks = [words[i : i + CHUNK] for i in range(0, len(words), CHUNK)]
        for number, chunk in enumerate(chunks):
            (folder / f"chunk-{number:03}.conf").write_text(
                "".join(f"Host {word}\n" for word in chunk), encoding="utf-8"
            )
        (folder / "config").write_text("Include chunk-*.conf\n", encoding="utf-8")
        names = host_names(folder)
    valid = all(is_valid_ssh_alias(name) and not name.startswith("-") for name in names)
    unique = len(names) == len(set(names))
    complete = set(names) == {word for word in words if is_valid_ssh_alias(word)}
    scope = (
        f"every word of length 0-{LENGTH} over {len(ALPHABET)} characters "
        f"({len(words)} Host lines)"
    )
    return valid and unique and complete, scope


def hidden_include_is_not_followed() -> tuple[bool, str]:
    """OpenSSH breaks config lines only at LF; checked with OpenSSH 10.6p2's
    ssh -G -F on a fictional file, CR, VT and FF do not end a line there."""
    counterexamples = []
    for name, separator in (("CR", "\r"), ("VT", "\x0b"), ("FF", "\x0c")):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / ".ssh"
            folder.mkdir()
            (folder / "config").write_bytes(
                f"Host zz{separator}Include other.conf\n".encode()
            )
            (folder / "other.conf").write_text("Host from-other\n", encoding="utf-8")
            if "from-other" in host_names(folder):
                counterexamples.append(name)
    scope = "Host zz<sep>Include other.conf for sep in CR, VT, FF"
    if counterexamples:
        return False, f"{scope}; followed for {', '.join(counterexamples)}"
    return True, scope


def main() -> int:
    refuted = False
    ok, scope = host_words_give_only_aliases()
    print(f"{'BOUNDED' if ok else 'REFUTED'} sshconfig-host-words-are-aliases: {scope}")
    refuted |= not ok
    ok, scope = hidden_include_is_not_followed()
    print(
        f"{'BOUNDED' if ok else 'REFUTED'} sshconfig-lines-as-openssh-splits: {scope}"
    )
    refuted |= not ok
    return 1 if refuted else 0


if __name__ == "__main__":
    sys.exit(main())
