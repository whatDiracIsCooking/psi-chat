---
name: test
description: >-
  Run psi-chat's pytest suite and ruff the right way and report the result
  honestly — which interpreter, how to be sure a worktree tests its own code,
  which tests call a live API, and what the suite does not cover. Use when the
  user asks to run tests, check a change, or verify an edit.
---

# Running the tests, and trusting the result

There is no CI and no git hook in this repo. A local run is the only check a
change gets, so report exactly what ran.

## Set up

```bash
ROOT=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
PY=$ROOT/.venv/bin/python
export PYTHONPATH=$PWD/src
$PY -c "import psi_chat; print(psi_chat.__file__)"    # must be under $PWD
```

Run from the root of the checkout under test. The `PYTHONPATH` line matters in
a worktree: the venv's editable install points at the main checkout, so without
it the tests pass or fail on someone else's code. If there is no venv, create
one as in "Development" in `README.md`.

Shell variables do not persist between Bash tool calls, so set these in the
same call as the commands below.

## Run

```bash
$PY -m pytest -rs -k "not (TestSyncCLI and copies)"   # fast: everything offline
$PY -m pytest -rs -k "TestSyncCLI and copies"         # the two live-API tests
$PY -m pytest -rs test/test_graph.py                  # one file
```

The fast set takes seconds. Use it while iterating, and run both sets before
calling a change done; they are independent, so they can run at the same time.

**The live-API tests.** `test_copies_new_pdfs` and `test_copies_companion_txt`
in `test/test_cli.py` run `psi sync` without mocking its title lookup, so each
PDF queries the real Crossref and Semantic Scholar APIs. When one rate-limits (HTTP
429), the client backs off and retries and the tests can take minutes. That
looks like a hang but is not one. The lookup's errors are swallowed, so a slow
run says nothing about the change. Give them a generous timeout or run them in
the background. New tests should mock HTTP with `respx`, as
`test/test_downloader.py` does.

## Lint

```bash
$ROOT/.venv/bin/ruff check <changed .py files>
```

`ruff check .` already reports findings on `main`, so a non-zero exit is not
by itself a regression. Compare against `main` and add no new findings. Leave
the old ones alone unless asked, rather than burying a change in lint fixes.

## What a green run does not cover

- **Embedding and vector search.** The ingest tests patch out
  `embed_and_store`, so the sentence-transformers and ChromaDB path is not run.
- **OCR output.** The tests check that the fallback is attempted and that it
  fails quietly, not that Tesseract reads text correctly. Tesseract is installed
  in the Docker image and may be missing on the host.
- **Live downloads.** arXiv, Crossref, Semantic Scholar and Unpaywall are mocked in
  `test/test_downloader.py`.
- **The image and the running server.** Nothing builds the `Dockerfile` or
  talks to a deployed server.

If a change touches one of these, exercise it directly or say it is unverified.
For the image, `docker compose build` then `docker compose run --rm psi --help`
checks that it builds and starts. Before running `docker compose up` in a
worktree, read the `worktree` skill's Docker note.

## Report

Say how many passed, failed and skipped, with the reason for each skip; whether
the live-API tests ran; whether lint has new findings; and which parts of the
change no test reaches.
