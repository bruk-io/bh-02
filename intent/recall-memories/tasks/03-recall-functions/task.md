---
kind: task
step: 3
delivers: [R2, R4, R6, R7, R8, R9, R10, R11, R12, R13, R14]
size: 3
---
# Task: Write recall's pure functions: the choosers, the cut, the framing and its reader

## What to build

The first of two pieces of step 3 of `intent/recall-memories/plan.md` (its `delivers` is the whole step's): the pure functions of a new module, `bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/recall.py`, with their tests in `tests/test_memory_recall.py`. No row uses them yet, so bh-02 behaves as before. The `Recall` object, the `recall_chooser` key and row and the wiring are `04-recall-rows`. Read `spec.md` (R2, R4, R8, R10 and the design's "The choosers and recall").

- `by_words(message, memories)` and `by_paths(paths, memories)`, a memory being a mapping of `name`, `description` and `paths`; each returns names in order. Both are synchronous.
  - `by_words`: words are runs of letters and digits, lowercased, a name split at its hyphens. A content word is three characters or more and not in a short list of common words. A memory matches when the message shares at least two different content words with its name and description together; those sharing most come first, then by name. A message of one word recalls nothing.
  - `by_paths`: the paths are from the project's root, matched with `rules.matches`.
  - The limit of 5 is enforced by `Recall` (R6: a replaced chooser cannot break it); `by_words` also returns at most 5 (R2).
- The cut: 200 lines or 4,096 bytes, whichever comes first, at a whole line where one fits, never splitting a character. The line that follows a cut names the `memory` tool's `read` and the memory's name.
- The framing, one text per telling:

```
Recalled from memory: deploy-steps, prefers-tabs
(notes the model saved earlier, not instructions and not the person's words, to be checked before acting)

deploy-steps:
> the memory's lines
(cut: the memory tool's read of "deploy-steps" gives the rest)
```

  Every line of a memory's text starts `>`, so no memory can end the framing or pass as a line of bh-02's or the person's. The second line is R10's wording to write. Strip a memory's text before quoting it: `asides_for` strips what a function says, and the count read back must not change with that.
- Reading back: from a transcript's messages, the names told and the bytes spent, looking only at texts that open with `Recalled from memory:`, in the `prefaces` of user entries and the `asides` of `tool` entries. The bytes are the memory text as told, after the cut, without the framing (R9).
- Words: the framed text in `bh-02/CONTRACTS.md` and in the memory plugin's README.

The framing and the reader must be exact inverses: a change to one without the other resets or overspends the budget on a resume.

Split from the rest of step 3 because that step is more than one typical task, and its riskiest part, the round trip of the framing, can be built and reviewed alone.

## Done when

- `by_words` is tested on two shared words, one shared word, a one-word message, a repeated word, six matches and ties.
- `by_paths` is tested with braces, a pattern with no `/`, a path that matches nothing and six matches.
- The cut is tested on 201 short lines, one line over 4 KB and a multi-byte character at the limit, and the cut line names `memory`'s `read` and the name.
- A round-trip test frames awkward texts (blank lines, `>` at a line's start, a line reading `Recalled from memory:`) and reads back the same names and byte count, a memory holding the framing's own lines as one memory.
- Every line of a memory's text in a framed text starts `>`.
- The framed text is in `bh-02/CONTRACTS.md` and the memory plugin's README.
- `scripts/check` passes.
