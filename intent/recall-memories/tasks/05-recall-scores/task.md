---
kind: task
step: 4
delivers: [R16, R17]
depends: [04-recall-rows]
size: 3
---
# Task: Score the word chooser on a labelled set and record the numbers

## What to build

Step 4 of `intent/recall-memories/plan.md`, whole: a labelled set that scores the shipped word chooser, `by_words` in `bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/recall.py`, and the last read of the docs. `memory/` is `bh-02/plugins/memory-cordis-plugin/`.

- `memory/tests/recall_set.toml` (new): invented memories (name and description) and at least 30 invented messages, each with the names it should recall, several with none. The repository is public: never copy from a real memory directory or session. Write the messages as a person would ask, before looking at which of them `by_words` gets right.
- `memory/tests/test_memory_recall_scores.py` (new): runs `by_words` over each message against all the set's memories, computes precision (the share of recalled memories that were expected) and recall (the share of expected memories that were recalled) over every pair, and compares them, to two decimals, with the numbers in the memory plugin's README.
- The memory plugin's README: the two numbers, and each missed and wrong case.
- There is no pass mark, and `by_words` is not tuned to the set. The owner decides from the numbers whether a model chooser is wanted (spec C6).
- Last read of `bh-02/CONTRACTS.md`, the memory README and `docs/bh-02/using/memory.md` against what was built.

## Done when

- The set holds at least 30 invented messages, several of which should recall nothing.
- The scoring test passes, and fails when a number in the README is changed.
- The README records precision, recall and every missed and wrong case.
- The pull request does not change `by_words`.
- `bh-02/CONTRACTS.md`, the memory README and `docs/bh-02/using/memory.md` describe recall as built.
- `scripts/check` passes.
