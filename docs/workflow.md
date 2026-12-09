# Workflow

Starting and finishing a task, and releasing. Who approves what is in
[AGENTS.md](../AGENTS.md).

## Start

Branch from an up-to-date `main`, with the prefix for the work: `feat/` new
behavior, `fix/` bug fixes, `refactor/` restructuring with behavior
unchanged, `docs/` documentation only, `test/` test-only changes, `ci/` CI
and build tooling, `release/` a release. Move the task to **Now** in the
[roadmap](roadmap.md) with its acceptance criteria.

## Finish

- [ ] The [CI checks](../.github/workflows/ci.yml) pass locally.
- [ ] If the screen, terminal handoff or SSH changed: the matching
  [manual checks](testing.md#manual-checks-in-a-real-terminal), recorded in
  the [validation log](validation.md).
- [ ] Docs updated where behavior changed: the [user guide](guide.md), the
  README for anything on it, [AGENTS.md](../AGENTS.md) for rules.
- [ ] A line under **Unreleased** in the [changelog](../CHANGELOG.md) for
  every change a user would notice.
- [ ] The task moved from **Now** to a row in **Done** in the
  [roadmap](roadmap.md).
- [ ] If Python, uv or Textual changed version: the findings in
  [sources](sources.md#installed-source-and-local-runs) checked again.
- [ ] `git diff` read once more for leftovers and accidental changes.

Then push and open the pull request. Its description names the task, what
changes for the user, the task's acceptance criteria ticked (their record once
the task leaves the roadmap) and what remains untested:

```text
git push -u origin <branch>
gh pr create --fill
```

Put the new PR's number in the task's Done row, commit and push that one
line before the review starts. Wait for CI on both systems and get a fresh
review of the whole branch; fix every critical and important finding. GitHub
runs no workflow for a pull request with a merge conflict, so resolve the
conflict first: rebase on `main` or merge `main`. Merge on the tested commit
only, which also deletes the branch on GitHub:

```text
gh pr merge <number> --merge --delete-branch --match-head-commit <full head SHA>
```

If another pull request is based on this branch, point it at `main` first
with `gh pr edit <its number> --base main`; deleting the branch it is based on
closes it instead.

After the merge:

```text
git switch main
git pull
git branch -d <branch>
```

Nothing needs recording afterwards: GitHub keeps the PR, its CI runs and the
merge.

## Releasing

A release gives `main` a version number. Releases get no roadmap task number;
this checklist is the whole procedure.

### Versions

The version lives only in `pyproject.toml` and changes only at a release,
never per edit or session. The [changelog](../CHANGELOG.md) has every release.

| Version | Policy |
| --- | --- |
| 0.4.x | A release of fixes only |
| 0.5.0 | The next release with new features |
| 1.0.0 | A deliberately chosen stable release, later |

Until 1.0.0, the changelog states every compatibility change.

### Checklist

1. Jadon chooses the version.
2. Branch `release/X.Y.Z` from `main`.
3. Set `version` in `pyproject.toml`, run `uv lock`, then `uv sync --locked`.
   The lockfile should change only in Workbench's own version.
4. Update every line that names the current release:
   `git grep -n "<previous version>" -- . ":!CHANGELOG.md" ":!docs/archive"`
   finds the install commands in the README and the user guide. A new minor
   version renumbers the policy table above (0.4.0 made it 0.4.x and 0.5.0).
   Change **Unreleased** in the roadmap's Done table to the new version, and
   check that the `pyproject.toml` description still fits.
5. In the changelog, rename **Unreleased** to `## X.Y.Z - YYYY-MM-DD` (the
   day the tag will be made) and add an empty **Unreleased** above it.
6. Run the full checks, a fresh `uv build` and the package check. Install the
   wheel as a tool in ignored folders (set `UV_TOOL_DIR` and
   `UV_TOOL_BIN_DIR` under `.local/`), with the install output kept for the
   validation log, and run the [app smoke check](testing.md#app-smoke-check)
   with it in [a real terminal](testing.md#manual-checks-in-a-real-terminal).
7. Pull request, CI, review and merge, as for a task. The release gets a "-"
   row in Done with its PR.
8. Tag the merge commit and push the tag (ask first; the tag is public as
   soon as it is pushed):

   ```text
   git tag -a vX.Y.Z -m "Release X.Y.Z" <merge commit>
   git push origin vX.Y.Z
   ```

9. With `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` set to ignored folders under
   `.local/`, run `uv tool install git+https://github.com/jkosber/ssh-workbench@vX.Y.Z`
   and check that `ssh-workbench --version` prints the new version. Check
   that the tag's CI passed.
10. In a fresh terminal without those variables, upgrade your own tool:
    `uv tool install --reinstall git+https://github.com/jkosber/ssh-workbench@vX.Y.Z`.

A GitHub Release or a package upload happens only when Jadon asks for one.
