---
name: audit
description: >-
  Verify that this repo's documentation still matches the code — README.md, the
  per-package READMEs, test/README.md, and the skills in .claude/skills. Use
  when the user asks to audit docs or skills for accuracy or staleness ("audit
  the skills", "are the READMEs up to date"). Extract each factual claim, check
  it against the code, and REPORT drift — don't silently rewrite the docs.
---

# Audit docs against the code

1. **List the target docs**: whatever was asked, or by default
   `git ls-files '*.md'`.
2. **Extract each checkable claim**: a path, function, command, flag, default,
   count, or cross-reference.
3. **Check it against the code.** Read the file or run the `--help`. A doc
   agreeing with another doc proves nothing.
4. **Report the drift** and propose fixes. Edit only if the user asked for
   fixes, and never guess a new value.

Check the branch first (`git status -sb`). If the checkout has uncommitted
changes, say whether you audited those or `origin/main`. In a worktree, set
`PYTHONPATH` as the `worktree` skill describes, or `psi --help` will describe
the main checkout's code.

## Where each claim's source of truth is

| Claim | Docs that make it | Source of truth |
|---|---|---|
| CLI commands and flags | `README.md` "CLI reference" | `src/psi_chat/cli.py`; the venv's `psi <cmd> --help` |
| MCP tools and how many there are | `README.md`, `src/psi_chat/mcp_server/README.md`, the `psi-query` skill, the docstring in `server.py` | the `@app.tool()` functions in `src/psi_chat/mcp_server/server.py` |
| Environment variables and defaults | `README.md`, `.env.example`, `env.example` | `src/psi_chat/config.py`; `compose.yml` for what reaches the container |
| Tables and columns | `src/psi_chat/graph/README.md`, the SQL in the `psi-query` skill | `src/psi_chat/graph/schema.py` |
| Modules in each package | `src/psi_chat/*/README.md`, `README.md` "Architecture" | the directory listing |
| Test files and what they cover | `test/README.md` | `test/` |
| Port, volumes, image contents | `README.md` | `compose.yml`, `Dockerfile`, `.mcp.json` |

Check both directions: documented things that no longer exist, and existing
commands, tools or variables that no doc mentions.

## Skills

For each `.claude/skills/<name>/SKILL.md`:

- `name:` in the frontmatter matches the directory name.
- The `description:` still says when to use it. It is what triggers the skill,
  so a feature removed from the code must leave the description too.
- Every path, command and flag it cites exists and behaves as described.
- Cross-references to other skills and their sections resolve.
- Facts that go stale quickly still hold, such as the `test` skill's notes on
  slow tests and lint, and the `pr` skill's statement that there is no CI.

## Memory

If asked to audit memory too, those files are in
`~/.claude/projects/<slug>/memory/`, not in the repo.

## Output

A list, most harmful first: **doc → claim → what is true → suggested fix**. A
command that fails when copied matters more than a stale count. If nothing
drifted, say so and name what you checked.
