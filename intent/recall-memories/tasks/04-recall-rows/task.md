---
kind: task
step: 3
delivers: [R2, R4, R6, R7, R8, R9, R10, R11, R12, R13, R14]
depends: [01-prefaces-broker, 02-memory-paths, 03-recall-functions]
size: 5
---
# Task: Recall memories in a running conversation, by words and by path

## What to build

The second of two pieces of step 3 of `intent/recall-memories/plan.md` (its `delivers` is the whole step's): recall works in a running conversation. It builds on the `prefaces` broker (`01-prefaces-broker`), the memory's `paths` (`02-memory-paths`) and the pure functions in `recall.py` (`03-recall-functions`). Read `spec.md` R2 to R14 and its design. `memory/` is `bh-02/plugins/memory-cordis-plugin/`.

- A `Recall` object in `memory/src/memory_cordis_plugin/recall.py`, given the auto memory directory, the project's root (`memory.places()`), the chooser and the transcript:
  - It lists the directory through `host_paths.directory_beneath`, keeps the `.md` files other than `MEMORY.md` whose names are slugs of 64 characters at most (add a public check in `keeping.py`, since `_SLUG` is private), reads each with `reading.read(path, [path], directory)`, and skips one that raises. It takes `description` and `paths` from `rules.frontmatter` (`paths` as `rules.rule` reads it: a list, or one comma-separated string) and tells the text after the frontmatter. It reads afresh on every call.
  - `preface(said)` and `aside(call)` hand the chooser only memories not yet told, ignore a returned name it did not offer, keep the first 5, and add each while it fits in what is left of 61,440 bytes. A memory that does not fit is not told.
  - `aside` takes the call's `touched` paths (absolute) from the project's root; one outside the project matches none. It also keeps what it told that the transcript does not hold yet, so two calls of one input never tell a memory twice. `preface` keeps nothing.
  - What was told and spent is read back from the transcript; there is no record besides it.
- `RECALL_CHOOSER = Key("recall_chooser")` in `libs/bh-02-keys/src/bh_02_keys/keys.py`, exported.
- `memory/src/memory_cordis_plugin/wiring.py`: a component `chooser` binds the key to a value holding `by_words` and `by_paths`. `auto` adds `MEMORY`, `ASIDES`, `PREFACES` and `RECALL_CHOOSER` to `inject`, declares a Protocol for the chooser and, when `host.auto_memory` is set, builds `Recall` and yields `prefaces.add(...)` and `asides.add(...)`. Add `id = "recall-chooser"`, `use = "memory:chooser"` to `bh-02/app/src/bh_02/bh-02.toml`, and export the new names from `__init__.py`.
- Root `pyproject.toml`: add `memory_cordis_plugin.recall:Recall.*`, and any other function there that reads a file, to the `no-impure-functions` budget, each with why.
- `memory/tests/test_memory_tool_composition.py`: its rows gain `memory:files` (with a `home` and `managed` of the test's own), `commands:registry` and `memory:chooser`, without which `memory:auto` never comes up. The same for the compositions in `bh-02/plugins/subagents-cordis-plugin/tests/test_agents_wiring.py` that expect the parent's `memory` tool.
- Words: `bh-02/CONTRACTS.md` (`recall_chooser`), `bh-02/GLOSSARY.md`, the memory plugin's README, `docs/bh-02/using/memory.md`, `docs/bh-02/how-it-works/prompt-and-asides.md`, `bh-02/app/README.md`.
- The docs say that disabling the `memory` row also turns auto memory off, since `memory:auto` now depends on it (the plan's first open question, which the owner has not answered; the plan recommends accepting it).

Leave as they are, per the plan's risks: no waiting for a slow chooser, a memory the model just read or saved can be recalled, and a call stopped after being told a memory through `tools` keeps it marked told until the conversation restarts.

It is a 5 because `memory:auto` gains four dependencies, which every composition holding it has to satisfy, and once-only and the budget have to hold across both ways of telling and a resume. It is not split further: `Recall` has no use without the rows, and the new dependencies and the test compositions have to change together.

## Done when

- In a booted composition, a message matching a memory has its text on the user entry, and a call whose `touched` matches a memory's `paths` has it in its `asides`.
- A row of a test's own at `recall-chooser` decides what is told, and the cap of 5 and once-only hold when it repeats and invents names.
- A memory is not told twice: by words then by path, by two calls before either is in the transcript, and by a `Recall` built over a transcript that already holds it.
- Memories up to 61,440 bytes are told, the next that does not fit is not, and a new `Recall` over the same entries has spent the same.
- A symlink, a hard link, `MEMORY.md`, a non-slug name, a 65-character name and a file in a subdirectory are none of them told or named.
- After the `memory-auto` row is revised over an empty transcript, a memory is told again.
- With no `memory-auto` row, and with no auto memory directory, the user entry has no `prefaces`; a sub-agent recalls nothing from its prompt or mail.
- The person is shown a note naming each recalled memory, with a message and with a result.
- The documents listed under Words describe recall.
- `scripts/check` passes.
