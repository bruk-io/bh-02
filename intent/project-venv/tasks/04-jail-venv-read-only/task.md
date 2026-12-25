---
kind: task
step: 4
delivers: [R9, R10, R11, R12]
depends: [01-spike-real-venv-jail, 03-venv-decision]
size: 5
---
# Task: Let the jail read the .venv and never write it

## What to build

Step 4 of the plan (R9 to R12). Read `intent/project-venv/spec.md` and step 4 of `intent/project-venv/plan.md` first. It builds on the function from task 03 (`host_paths`) and the trial from task 01, recorded in `bh-02/plugins/runner-cordis-plugin/README.md`. Copy that record into this pull request.

In `bh-02/plugins/runner-cordis-plugin/src/runner_cordis_plugin/jail.py`, `planned` asks the task 03 function about `cwd/.venv`, passing the home directory, `CREDENTIALS` under it and `host.secrets`. Then:

- When `.venv` is a directory, usable or not, add it to the write denies, after `allow` is applied, so no row setting lifts it. Never add a deny for an absent or linked `.venv`: brig holds an absent deny with a directory it makes, which would create a `.venv` (R4, C8, C9).
- When the `.venv` is usable, pass its resolved interpreter and links to `spec_for` (`bh-02/plugins/runner-cordis-plugin/src/runner_cordis_plugin/policy.py`) as `interpreters` and `links`, beside bh-02's own, and deny the installation where it lies under a writable root.
- Add the `.venv`, the installation and the links to the readable trees only when `argv[0]` is the `.venv`'s interpreter, so that task 05's fallback start on bh-02's interpreter is not refused for the same paths that refused the first one.

Add `bh-02/plugins/runner-cordis-plugin/tests/test_runner_venv.py` with the policy tests and the real-jail tests. The real-jail tests skip on a Mac, so run `scripts/linux-jail-check`. Keep paths on a test program's argv relative: the policy binds an absolute argument's directory to be read, which can make a deny assertion pass with no deny.

Update `bh-02/plugins/runner-cordis-plugin/README.md`, including its line that says a project's `.venv` on another Python is not denied.

This is a 5 because it changes what a jail reads and writes, on mounts that only Linux can show. It is not split: a jail that reads the `.venv` before it denies writes to it would break R10.

## Done when

- Real jail: a `uv venv` on a Python outside the project starts, and an input imports from it (R9).
- Real jail: creating, changing, renaming and removing inside `.venv`, and renaming `.venv`, all fail, also with `.venv` in `write` or `allow` (R10).
- The policy test shows no deny for an absent or linked `.venv`.
- Real jail: with the installation and its link planted under the project, writing the interpreter, writing a standard library file and replacing the link all fail (R11).
- The readable trees gained are only the `.venv`, the installation and the links, and a `.venv` pointing into the home directory, a parent of it, `~/.ssh` or a secret adds nothing (R12).
- Each denial test has been shown to fail with its deny taken out, and the pull request says so.
- `scripts/check` and `scripts/linux-jail-check` pass.
