---
kind: task
step: 1
delivers: []
size: 3
---
# Task: Spike: will brig's jail take a real .venv

## What to build

This is step 1 of the plan, whole. The question: does brig 0.1.0's bubblewrap jail (`brig.create_bwrap_jail`) accept and correctly mount a real project `.venv` whose interpreter lives outside the project (spec C13)?

Read `intent/project-venv/spec.md` and step 1 of `intent/project-venv/plan.md` first.

Work in a `scripts/linux-jail-check --shell` line (Docker), with a throwaway script that is not committed. Make a `uv venv` in a project on a uv-managed Python outside the project. Start a jail with a policy that reads the `.venv`, the Python installation and each link on the way from `.venv/bin/python` to it, and denies writes to `.venv`. Run the interpreter in the jail, import a package installed in the `.venv`, and try to write in it. Try each of these too:

- `lib64`, where `uv venv` or `python -m venv` makes it.
- An interpreter reached through a link that is not the last step (`~/.local/bin/python3.12`).
- A `write` root that is `.venv` itself, with the deny on it.

Task 04 is built on the answer, and task 05 through it. If brig cannot mount the interpreter, stop and take the finding back to the spec.

The plan says to record the result in the pull request of the first task that depends on this one (task 04). A task needs a file to merge, so the answer is also written in `bh-02/plugins/runner-cordis-plugin/README.md`; task 04 copies it into its pull request.

This is a 3 because it commits no code and its cases are listed, but brig has not been tried with any of them.

## Done when

- `bh-02/plugins/runner-cordis-plugin/README.md` says, under a heading about a project's `.venv`, what brig accepted and what it refused for: the plain `uv venv` case, `lib64`, the link that is not the last step, and `.venv` as a `write` root.
- The README gives the brig version and the command that was run, so the trial can be repeated.
- The README says whether step 4's approach holds as planned, or what has to change in the spec.
- The throwaway script is not committed, and `scripts/check` passes.
