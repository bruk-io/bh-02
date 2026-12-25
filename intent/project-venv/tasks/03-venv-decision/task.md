---
kind: task
step: 3
delivers: [R6]
size: 5
---
# Task: Decide which interpreter a project's .venv gives

## What to build

Step 3 of the plan (R6). Read `intent/project-venv/spec.md` and step 3 of `intent/project-venv/plan.md` first. R5, R12 and R13 set what this function has to refuse.

Add `libs/host-paths/src/host_paths/venv.py`, standard library only, exported from `host_paths/__init__.py`. A shell function takes the project root, the home directory and the paths that are never admitted; a pure function decides over what it read. The answer is one of:

- no `.venv`;
- unusable, with the reason;
- usable, with `.venv/bin/python`, the version, the installation directory and the links on the way.

It reads `.venv/pyvenv.cfg` (`version_info` as uv writes it, `version` as `venv` does) with `read_beneath`, so no link is followed and the size is capped. It follows `bin/python` by reading links only. It runs nothing. The model may have written this `.venv` (spec C8), so it must also never block on a pipe.

Unusable: `.venv` is a link; the version is below 3.12 or cannot be read; the interpreter leads nowhere; the installation has no standard library of that version under `lib`, is the home directory or a parent of it, is at or under a path never admitted, or is or holds the project root (plan, open question 1).

Only `root/.venv` is looked at. Nothing reads `VIRTUAL_ENV` or a parent directory.

Also:

- Move `CREDENTIALS` from `bh-02/plugins/runner-cordis-plugin/src/runner_cordis_plugin/policy.py` into `venv.py`, export it from `host_paths`, and import it back in `policy.py` (plan, open question 2).
- Add the reading function to `[tool.pypeeker.no-impure-functions].exclude` in `libs/host-paths/pyproject.toml`.
- Update `libs/host-paths/README.md` and `libs/host-paths/CLAUDE.md`.
- Add `libs/host-paths/tests/test_host_paths_venv.py`.

This is a 5 because what it admits widens what the jail reads (C6), from input the model can write, with many separate refusals. It is not split: the reading and the deciding are one answer that no caller can use half of.

## Done when

- `test_host_paths_venv.py` has a case for no `.venv`, a usable one, and each unusable reason listed above.
- It reads `pyvenv.cfg` both as uv and as `venv` write it.
- It shows that `VIRTUAL_ENV` and a `.venv` in a parent directory change nothing.
- `venv.py` makes no `subprocess` call and imports only the standard library and `host_paths`.
- `CREDENTIALS` is defined once, in `host_paths`, and `policy.py` imports it.
- `scripts/check` passes, gates included.
