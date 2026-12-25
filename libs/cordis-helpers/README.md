# cordis-helpers

Conveniences a cordis plugin may reach for. cordis itself stays the paper's mechanisms and
nothing else; this package is patterns built on them, with no domain in them.

- **`Registry[T]`**: entries by name, each registration returning its own remover. The
  paper's service broker (section 6.2) minus any notion of what the entries are: one row
  provides a registry, many rows `yield registry.register(name, entry)` into it, consumers
  depend on the registry and never on a contributor. Every subset can be withdrawn in any
  order, and entries are read by name, so registrations under different names commute
  (Definition 44). Two rows registering one name do not: the second is refused, whichever it is.
- **`Hooks[F]`**: a set of callables with the same discipline, for guards, listeners and
  policies where order must not matter. It iterates in the order added, so a reader that makes
  anything of what the hooks say sorts it.
- **`while_up(work, failed)`**: run a coroutine (or a task the row made) for as long as a row is up. It starts the task
  and returns the inverse that cancels it and waits for it, which the row yields. cordis does
  not own the task, so an error that ends the work goes to `failed` and nowhere else.
- **`perform(jobs, failed)`** (and `Job`): work a row owns, put on a queue by code that runs
  in another row's task (a slash command, which runs in the task of the row that read the line)
  and run one job at a time by the row's own `yield while_up(perform(jobs, failed), lost)`. A job that
  restarts what the caller depends on would cancel itself half-way in the caller's task; in the
  row's own, it runs to the end, and leaves with the row. A job that fails is reported to
  `failed` (one line; awaited when it returns an awaitable, as a row telling the person does)
  and the next still runs.

- **`require(value, contract, what)`** and **`configured(raw, want, owner)`**: what a component
  checks first. cordis links by key alone and passes configuration through as written, so a
  component that needs a shape or a dataclass of settings says so, and fails its row with a
  message that names what is wrong.

- **TOML layers** (`Row`, `compose`, `parse_layer`, `format_layer`, `read_layer`): a
  composition as `[[plugin]]` rows, patched by id, composed into the entries `cordis.loader`
  reconciles to. cordis has no layers of its own; its loader takes a `Tree`.
- **`resolve(use)`, `scan(module)` and `PluginResolver`**: what a `use` names
  (`plugin:component` through the `cordis.plugins` entry points, or `module:attribute`), as the
  `Resolver` `cordis.loader` asks its host for.

- **`held(manager)`**: for a row that holds an async context manager for as long as it is up. It
  enters it and hands back what it gave with the inverse that leaves it, which the row yields.
- **`providing(key, value)`**, **`mounted(ctx, component)`**, **`waiting_on(fiber)`** and
  **`dismiss(fiber, grace=None)`**: rows a host or a row puts up and takes down itself.
  `providing` is how a host publishes what it holds (its loader, its lifecycle hooks). `mounted`
  is `ctx.use` typed as the `Fiber` it builds. `dismiss` retires a row and everything it used and
  takes them out of the registry (O-Retire alone leaves their claims standing); with `grace` it
  cancels a setup that never returns. A subtree that must read none of the outer bindings is
  cordis's own `ctx.seal(expose)`.
- **`Watched`**, **`LifecycleEvent`** and **`lost(ctx)`**: a `Runtime` that says what each row
  does (`reload`, `bind`, `active`, `unloading`, `unbind`, `inactive`, `failed`,
  `failed-inactive`, `teardown-error`, `cancelled`, `work-failed`, `observe-failed`) to the
  listeners in its `lifecycle`. cordis emits nothing: the paper observes a composition by
  reading it. `lost(ctx)` is what a row passes `while_up` as `failed`.
- **`Composition(runtime, layers, overrides)`**: layer files reconciled through
  `cordis.loader`, with what a program that runs from them needs: `entries`, `rows`, `status`,
  `explain`, `restart`, `reload`, `settle`, `watch`, `close` and `unsatisfiable`. Rows restarted together
  are all down, with every row they used, before any comes back. A restart begun runs to its
  end even if its caller is cancelled, since taking the rows down can end the caller (a
  `perform` queue restarting its own row); `close` stops one in flight, and a host calls it
  before `Runtime.shutdown`. `settle` waits for a
  change still being issued and then for the rows: `Runtime.settle` alone can return between a
  restart taking a row down and putting it back. It is the value a host publishes
  as its `loader`. A `use` that names no component is a row that fails (`unresolved: ...`), not
  an error that stops the rest (`LenientResolver`).
- **`Allowance(seconds, clock, sleep)`**: seconds of work. `await spent()` returns once that many
  unpaused seconds have passed (never for 0), `renew()` gives one more of the same size, and
  `hold()` / `release()` say whether new work under it has to wait. The allowances a piece of
  work is under travel with its asyncio context: `under(allowance)` adds one for a block,
  `paused()` stops the count of all of them while a question is open (pauses are counted),
  `await clear()` returns once none is held, and `without_allowances()` is a context with none,
  for a task that must not inherit them.

Depends on `cordis` only. A plugin that uses it depends on `cordis-helpers`, which is a
library, not another plugin.
