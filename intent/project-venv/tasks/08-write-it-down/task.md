---
kind: task
step: 8
delivers: []
depends: [04-jail-venv-read-only, 05-worker-on-venv, 06-say-interpreter, 07-startup-checks-on-venv]
size: 2
---
# Task: Document running the REPL on the project's .venv

## What to build

Step 8 of the plan. It delivers no requirement; it closes the work. Read `intent/project-venv/spec.md` and the code as tasks 04 to 07 left it. Each of those tasks updates the README beside its own code; this one updates the shared documents:

- the `python` and `runner` entries of `bh-02/CONTRACTS.md`;
- the terms in `bh-02/GLOSSARY.md`;
- `docs/bh-02/how-it-works/python-tool.md`;
- `docs/bh-02/how-it-works/jail-and-approval.md`.

Say:

- which interpreter runs, and the fallback;
- what is read-only, and where that does not hold: without a jail, and when `.venv` is absent or a link;
- that a `uv sync` which rebuilds `.venv` on the host ends a running jail;
- that without a jail, the `.venv`'s interpreter and `.pth` files run unasked (spec C7).

## Done when

- Each of the four files says what the list above asks, where its subject covers it.
- No statement in them still says an input runs only on bh-02's interpreter.
- What they say matches the code on `main`, not only the plan; any difference found is named in the pull request.
- `scripts/check` passes.
