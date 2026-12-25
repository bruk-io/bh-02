---
kind: task
step: 2
delivers: [R5]
size: 2
---
# Task: Save a memory's paths with the memory tool

## What to build

Step 2 of `intent/recall-memories/plan.md`, whole: the `memory` tool's `save` takes an optional `paths`, a list of globs matched from the project's root, and writes it to the topic file's frontmatter. Nothing reads it until recall does. Requirement R5 is in `spec.md`. `memory/` is `bh-02/plugins/memory-cordis-plugin/`.

- `memory/src/memory_cordis_plugin/keeping.py`: the tool's spec `MEMORY` gains `paths` (an array of strings, described as globs from the project's root, used by `save`). `Save` gains `paths: tuple[str, ...] = ()`. `_saved` refuses a value that is not a list of text, an empty or blank pattern and a pattern of more than one line, each error saying what to fix.
- `topic_text` writes `paths:` and one `  - "PATTERN"` line each, only when there are any, so `rules.frontmatter` reads them back.
- `directory.py` needs no change: a refusal is returned before it is reached.
- Words: the `memory` tool's shape in `bh-02/CONTRACTS.md`, the memory plugin's README.

## Done when

- A save with `paths` reads back through `rules.frontmatter` as the same patterns, one with braces and commas included.
- A value that is not a list of text, an empty or blank pattern and a pattern of two lines are each refused with what to fix, and nothing is written.
- A save without `paths` writes a topic file with no `paths` line.
- `bh-02/CONTRACTS.md` and the memory plugin's README describe `paths`.
- `scripts/check` passes.
