---
name: worktree
description: >-
  Create and clean up lightweight git worktrees under .claude/worktrees/ for
  isolated work (a feature, a spike, a parallel agent, a risky refactor). Use
  when the user asks to make, list, or remove a worktree, wants an isolated
  checkout without touching the main one, or asks to sweep/clean up worktrees
  whose branches have already been merged into main — including the teardown
  that `/pr full` runs after its merge.
---

# Worktrees under `.claude/worktrees/`

A worktree is a second checkout of this repo on its own branch, living in
`.claude/worktrees/<name>/`. That path is git-ignored. Several Claude sessions
may share the main checkout, so it can be on any branch and hold someone else's
uncommitted edits: never switch its branch or clean it up to make room for your
own work. Make a worktree instead.

## Create, then enter

```bash
git fetch origin main
git worktree add --no-track -b <name> .claude/worktrees/<name> origin/main
```

Then switch the session into it:

```
EnterWorktree {"path": ".claude/worktrees/<name>"}
```

- Fork from `origin/main`, not from HEAD: the main checkout may be on another
  branch, or behind.
- `--no-track` keeps `origin/main` from becoming the new branch's upstream.
- To attach a branch that already exists:
  `git worktree add .claude/worktrees/<name> <branch>`.
- `EnterWorktree {"name": "<name>"}` creates and enters in one call, for when
  the default base and branch name are fine.

## What a fresh worktree lacks

Git-ignored files are not carried over: no `.venv/`, `.env`, `data/` or PDFs.

**Python.** Reuse the main checkout's venv, but set `PYTHONPATH`. `psi-chat` is
installed there in editable mode, pointing at the *main checkout's* `src/`, so
without it the worktree's tests silently run against the wrong code:

```bash
ROOT=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
export PYTHONPATH=$PWD/src
"$ROOT/.venv/bin/python" -c "import psi_chat; print(psi_chat.__file__)"   # must be under the worktree
```

If the branch changes the dependencies in `pyproject.toml`, give the worktree
its own venv (see "Development" in `README.md`). Do not `pip install` into the
shared one: `pip install -e` there would repoint every checkout at this one.

**Docker.** Compose names its project after the directory, so
`docker compose up` in a worktree builds a separate image and starts with an
empty `psi-data` volume, not the user's library. It also publishes port 8321,
which collides with a server already running from the main checkout.

**Library data.** Outside Docker, `PSI_DATA_DIR` defaults to `./data`, so `psi`
run in a worktree sees an empty library. Do not point it at the real one to
test a schema or ingest change; copy the data first.

## List

```bash
git worktree list
```

## Clean up one worktree

Leave it first if the session is inside it
(`ExitWorktree {"action": "keep"}`), then from the main checkout:

```bash
git -C .claude/worktrees/<name> status --porcelain   # must be empty
git worktree remove .claude/worktrees/<name>         # refuses if dirty
git branch -d <name>                                 # refuses if unmerged
```

If either command refuses, find out why before using `--force` or `-D`. Those
discard work, so they need the user's say-so, except for `-D` on a branch
confirmed merged as described below. Ignored files (a local `.venv/`, `data/`)
do not show in `status` and are deleted with the checkout.

If the worktree ever ran `docker compose`, run `docker compose down` in it
before removing it. Its `psi-data` volume outlives that; add `-v` only if the
volume holds nothing the user wants.

`git worktree prune` clears the records of worktrees deleted by hand.

## Sweep worktrees already merged into main

`origin/main` is the truth, not local `main`: run `git fetch origin main` first.
Then for each worktree under `.claude/worktrees/`:

1. **Dirty** (`status --porcelain` is non-empty): keep and report it.
2. **No commits of its own** (the tip is an ancestor of `origin/main`, and no
   merged PR has that branch): it may be a session that has just started. Keep
   it unless the user confirms.
3. **Merged**: remove the worktree and its branch when either holds:
   - a merged PR's head is exactly the local tip. Compare `git rev-parse <branch>` with
     `gh pr list --state merged --head <branch> --json number,headRefOid`;
   - `git cherry origin/main <branch>` prints only `-` lines, and at least one.

   PRs here are rebase-merged, which gives the commits new SHAs, so
   `git branch -d` refuses. `-D` is safe once one of these checks has passed.
4. **Anything else** is unmerged: keep and report it.

Finish with one line per worktree: removed, kept (dirty), kept (unmerged), or
kept (no commits). Never force-remove anything during a sweep.

## `/pr full`: ship, then tear down

`/pr full` is the `pr` skill plus this teardown. A bare `/pr` leaves the
worktree in place. Once the PR's state is `MERGED`:

1. `ExitWorktree {"action": "keep"}`, which only moves the session out.
2. Follow "Clean up one worktree", using `git branch -D <name>` because of the
   rebase merge.

If the PR did not merge, leave the worktree in place and say so.
