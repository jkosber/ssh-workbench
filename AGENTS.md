**Extends ~/.claude/CLAUDE.md**

# SSH Workbench: agent guide

When these rules and a task disagree, stop and ask Jadon.

| Need | Read |
| --- | --- |
| What to build next | [Roadmap](docs/roadmap.md) |
| Starting and finishing a task, and releasing | [Workflow](docs/workflow.md) |
| Manual checks in a real terminal | [Testing](docs/testing.md) |
| Where manual evidence is recorded | [Validation](docs/validation.md) |
| Publishing anything drawn from the repository | [Publishing](docs/publishing.md) |
| What users see | [User guide](docs/guide.md) |

## Approvals

Each of these needs Jadon's authorization for that action: commits, pushes,
pull requests, merges, version changes, tags, releases, publication of
anything drawn from the repository, visibility changes, infrastructure
changes, and use of any real SSH target or browser URL, with the approval
naming it. Commits, a push and a pull request may be authorized together when
a task starts; merges, versions, tags and real targets are always asked
separately.

## What no check catches

| Rule | Detail |
| --- | --- |
| Public repository | Everything pushed can be read by anyone. Real host names, accounts, infrastructure details and workspace notes stay out of Git; fixtures and screenshots are fictional; private files go in ignored `.local/`. Read the staged file list before every commit |
| Manual runs | Any `uv run --locked ssh-workbench` with alias machines runs `ssh -G` on the real SSH config, `Match exec` included, and checks every port, the example file's fictional names too; without `--config` it also loads and edits the developer's real machine file. First point `APPDATA`, `XDG_CONFIG_HOME` and `SSH_WORKBENCH_SSH_DIR` at folders under `.local/` |
| Real terminal | The gate is headless. A change to the screen, the terminal handoff or SSH also needs the native check scripts that `docs/testing.md` describes, in Ghostty or Windows Terminal; say what was not checked |
| Scope | Only the requested task, one task per branch; no controls for features the roadmap defers |
| Tests first | The failing test goes in its own `test:` commit before the code that makes it pass |
| Changelog | A change a user would notice gets a line under Unreleased in `CHANGELOG.md`, and an edit to the user guide where it describes the behavior |

The gate is the `checks` job in `.github/workflows/ci.yml`: run its commands
in order and read their output before calling a change done. Its tests carry
the safety boundaries (network only in `status.py`, argument lists without a
shell, where files are written, where `ssh -G` may run): when one fails, fix
the code, not the test's allowlist.
