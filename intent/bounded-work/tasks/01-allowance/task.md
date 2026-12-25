---
kind: task
step: 1
delivers: []
size: 3
---
# Task: An allowance: seconds that can be paused and held

## What to build

Step 1 of `intent/bounded-work/plan.md`, which is groundwork for steps 2 to 4 and delivers no
requirement by itself.

Add `libs/cordis-helpers/src/cordis_helpers/allowance.py`, standard library only, and re-export its
public names from `cordis_helpers/__init__.py`:

- `Allowance(seconds, clock, sleep)`: `await spent()` returns once that many unpaused seconds have
  passed, and never returns for 0. `renew()` gives one more of the same size. Pauses are counted, so
  two open questions need two answers before time runs again.
- A context variable holds the allowances the running work is under. `under(allowance)` adds one for
  a block, `paused()` pauses every one of them for a block, and `without_allowances()` gives a copy
  of the context with none, for a task that must not inherit them.
- `hold()` and `release()` on an allowance (with a `held` reading), and `await clear()`, which returns
  once none of the context's allowances is held. Pausing stops the count. Holding stops new work: the
  sub-agent limit (a later task) uses it.

Add `libs/cordis-helpers/tests/test_helpers_allowance.py`, with a fake clock and sleep. Put the
functions that mutate in the purity budget in `libs/cordis-helpers/pyproject.toml`, each with why, and
allow in the gates any public name nothing in the repository uses yet (the plan lists the root
`pyproject.toml`). Describe the module in that library's `README.md` and in the layout in its
`CLAUDE.md`. Do not touch `libs/cordis`.

## Done when

- Tests show that paused time is not counted and that pauses nest.
- Tests show that 0 never ends and that a renewed allowance ends again after one more of its size.
- A test shows that a task made with `without_allowances()` pauses nothing of its maker's.
- A test shows that `clear()` waits while an allowance of the context is held and returns once it is
  released.
- `libs/cordis-helpers` still depends on nothing new, and its `README.md` and `CLAUDE.md` name the module.
- `scripts/check` passes with no gate weakened beyond the named budget and allow entries.
