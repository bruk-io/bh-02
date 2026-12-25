---
kind: task
step: 5
delivers: [R15]
depends: [04-run-command]
size: 3
---
# Task: Prove a headless run by a real launch and document it

## What to build

Step 5 of `intent/headless-mode/plan.md`; the spec's R15, plus the real launch that the plan's Proof
gives for R1, R10 and R11. `bh-02 run` exists from the task this depends on.

`bh-02/app/tests/test_real_launch.py`: run the installed `bh-02` script with pipes on standard
input, output and error (no pty), with a fake model, never a real service or credential.

The docs say how to run headless (`bh-02 [group options] run [--allow-all] [TASK]`, the task from the
argument or standard input, the answer on standard output and the rest on standard error, the exit
statuses), what is refused without the flag and what `--allow-all` allows, and say plainly that
`--no-jail --allow-all` runs the model's code with the person's permissions and nothing asked:

- `bh-02/app/README.md`
- `docs/bh-02/how-it-works/jail-and-approval.md`
- `docs/bh-02/reference/command-line.md` (including the new `--help` block)
- `bh-02/CONTRACTS.md` and `bh-02/GLOSSARY.md`
- `bh-02/plugins/tui-cordis-plugin/README.md`

No benchmark is built or run.

## Done when

- `test_real_launch.py` shows `bh-02 --no-jail run "hi"` with pipes printing exactly the fake reply on standard output and exiting 0, with no terminal.
- It shows a run with no usable model exiting non-zero with nothing on standard output.
- It shows SIGINT and SIGTERM each exiting non-zero (130 and 143).
- Each page listed says what R15 asks, and the pages about what is allowed say that `--no-jail --allow-all` runs the model's code with the person's permissions and nothing asked.
- `scripts/check` passes, its docs step included.
