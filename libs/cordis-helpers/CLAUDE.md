# cordis-helpers

Patterns built on cordis with no domain in them. `README.md` says what each one is; this file
is where things go and what the gate holds.

## Layout

- `src/cordis_helpers/registry.py`: `Registry[T]` and `Hooks[F]`. `__init__.py` only re-exports.
- `src/cordis_helpers/jobs.py`: `held`, the inverse of a context manager a row holds;
  `while_up`, the inverse of a task a row keeps running; and `perform` and `Job`, a row's queue of
  its own work (bh-02's `jobs` row runs the restarts commands ask for through one).
- `src/cordis_helpers/allowance.py`: `Allowance`, seconds of work that can be paused and held,
  and the context they travel in: `under`, `paused`, `clear` and `without_allowances`.
- `src/cordis_helpers/contracts.py`: `require` and `configured`, a component's checks of the
  value under a key and of its configuration, with the messages a person reads.
- `src/cordis_helpers/layers.py`: TOML layers, patched by row id, composed into
  `cordis.composition.Entry` values.
- `src/cordis_helpers/plugins.py`: `resolve`, `scan` and `PluginResolver`, the component a `use`
  names.
- `src/cordis_helpers/rows.py`: `providing`, `mounted`, `waiting_on`, `dismiss` and `down`
  (return once nothing at or beneath a row is in transition).
- `src/cordis_helpers/lifecycle.py`: `Watched`, `LifecycleEvent` and `lost`: a `Runtime` that
  says what each row does.
- `src/cordis_helpers/hosting.py`: `Composition`, layer files reconciled through
  `cordis.loader`, with status, restart and watch; `LenientResolver`, under which a `use` that
  names nothing is a row that fails.
- `tests/test_helpers_registry.py`: tests through the public names; the one that runs a
  `Runtime` checks that contributors come and go by their removers, yielded as inverses, without
  reloading the broker.
- `tests/test_helpers_jobs.py`: the queue, and the same on a `Runtime`: jobs one at a time, in
  order, and none after the row leaves; `while_up`'s stop and its report of a failure; `held`.
- The other `tests/test_helpers_*.py`: one per module of the same name.

## What belongs here

A pattern moves here once a second plugin needs it, and only if it names no domain: no keys,
no row ids, nothing about what the entries are. It depends on `cordis` alone. Anything that
knows about an app stays in that app's plugin; anything that is one of the paper's mechanisms
belongs in `cordis`.

## The gate

`pyproject.toml` here keeps its own `[tool.pypeeker]` gate, run by `scripts/arch-check` with the
rest. Everything under `cordis_helpers.*` is pure except the names in
`[tool.pypeeker.no-impure-functions].exclude`: the registrations and their removers, which
mutate their own registry by design, `while_up`'s report, and the two looks at a layer file. Adding a name there is a design decision; write the reason
next to it as the existing entries do.
