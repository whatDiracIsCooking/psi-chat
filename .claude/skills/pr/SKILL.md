---
name: pr
description: >-
  Ship the current work: commit the relevant changes, push the branch, open a
  GitHub PR with gh, and merge it. Use when the user asks to "PR this", "ship
  it", "commit/push/merge", or otherwise wants the working-tree changes landed
  on main end to end. `/pr full` also removes the worktree afterwards. Requires
  an authenticated gh.
---

# Commit → test → push → PR → merge

Take the current changes all the way to `main`. `/pr` leaves the worktree in
place afterwards; `/pr full` removes it.

## 1. Commit the relevant changes

- **Never commit on `main`.** If the session is on it, make a branch or, better,
  a worktree (the `worktree` skill).
- Read `git status` and `git diff`, then stage the files that belong to this
  task by name. No blanket `git add -A`: other sessions may share the checkout.
- This repo is **public**. Check the staged diff for API keys, tokens, email
  addresses, PDFs and library data. `.env`, `data/` and `raw_pdf/*` are
  git-ignored; never force-add them.
- If the change alters a CLI command, MCP tool, environment variable or module,
  update the docs that describe it in the same PR. The `audit` skill's table
  says which ones.

## 2. Test

There is no CI, so this is the only gate. Run the `test` skill's full set and
lint on the commit you are about to push. For a change with no code in it, such
as docs or skills, check instead that the commands and paths it cites work.

## 3. Push

```bash
git fetch origin main
git log --oneline HEAD..origin/main     # anything new on main?
git push -u origin <branch>
```

If `main` has moved, `git rebase origin/main` and test again before pushing. If
the branch was already pushed, use `--force-with-lease`, never `--force`.

## 4. Open the PR

```bash
gh pr create --title "<concise title>" --body "<what, why, and what was tested>"
```

State what ran and what was not verified. With no CI, the PR body is the only
record of it.

## 5. Merge

```bash
gh pr view <number> --json mergeable,mergeStateStatus,headRefOid
gh pr merge <number> --rebase --match-head-commit <sha you tested>
```

- `--rebase` replays the branch's commits onto `main`, so tidy them first.
- Do not use `--auto`: no required checks exist for it to wait for.
- Do not pass `--delete-branch`: it also tries to switch the local checkout to
  `main`, which fails when another worktree has it. GitHub deletes the remote
  branch on merge.
- `mergeable` can read `UNKNOWN` for a few seconds after a push; ask again. If
  it is `CONFLICTING`, rebase, test and push again.
- If checks do show up in `gh pr checks <number>`, CI has been added since this
  was written: wait for them, and update this skill.

**Stop after step 4** and hand the PR over when a test fails, when the user
asked for a PR but not a merge, or when the change could damage an existing
library (a migration or deletion in `src/psi_chat/graph/`) and the user has not
said they accept that.

## 6. After the merge

Confirm it landed: `gh pr view <number> --json state` must say `MERGED`.

Then update local `main`. Look at `git worktree list` first:

```bash
git fetch origin main:main                                 # main is not checked out anywhere
git -C <checkout on main> merge --ff-only origin/main      # main is checked out there (fetch first)
```

If either refuses, report it rather than forcing it. Leave a checkout that is on
another branch alone.

- **`/pr`**: leave the worktree in place for follow-up work.
- **`/pr full`**: remove it, following "`/pr full`: ship, then tear down" in the
  `worktree` skill.
- On a plain branch with no worktree, switch off it and run
  `git branch -D <branch>`. `-d` refuses because the rebase merge created new
  SHAs.
