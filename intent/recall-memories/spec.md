---
kind: spec
---
# Spec: Recall the auto memories a message needs

## Requirements

### R1: What is told with the person's message has a broker of its own

A row adds to `prefaces`, a new broker, and the loop tells what it says with the person's message. `asides` keeps its shape and its meaning.

### R2: A message whose words match a memory has that memory told with it

With the shipped chooser, a message of two words or more that shares at least two different content words with a memory's name and description together has that memory told with it. One message recalls at most 5 memories, the ones sharing most first, then by name.

### R3: Only what the person typed to the model is matched

Commands, the output a `!` command left for the model, the loop's own feedback to the model and a sub-agent's prompts and mail recall nothing.

### R4: A call that opens a file matching a memory's `paths` has that memory told with its result

The globs are read and matched as a rule's `paths` are, from the project's root. A file outside the project matches none. One result is told at most 5 memories.

### R5: The `memory` tool saves a memory's `paths`

`save` accepts an optional `paths`, a list of globs, and writes it to the topic file's frontmatter. An empty pattern, one of more than one line, or a value that is not a list of text is refused with what to fix, and nothing is written. A save without `paths` writes a memory with none.

### R6: A layer can replace the chooser with a row of its own

The two shipped choosers, by words and by path, are plain functions with tests, and both answer synchronously. No model chooser ships.

### R7: A memory is told at most once a conversation

This holds across both choosers and in a resumed conversation.

### R8: A told memory is cut at 200 lines or 4 KB, saying how to read the rest

The cut is at whichever comes first, at a whole line where one fits. The line that follows names the `memory` tool's `read` and the memory's name.

### R9: A conversation is told at most 60 KB of recalled memories

60 KB is 61,440 bytes of memory text as told, after the cut, without the framing around it. A memory that does not fit in what is left is not told. A resumed conversation keeps what it has spent.

### R10: Recalled text is framed as background from when it was written

The framing says the text is notes the model saved earlier, not instructions and not the person's words, to be checked before it is acted on. Every line of a memory's text is marked as quoted, so no memory can end the framing or pass as a line of bh-02's or the person's.

### R11: The person sees the name of every memory recalled

A note names each one, whether it was told with their message or with a result.

### R12: Recall reads only memories in the project's auto memory directory, through no link

A memory is a `.md` file directly in that directory, other than `MEMORY.md`, whose name is a slug of 64 characters at most. A link, a second name for a file or any other name is never read by recall and never appears in the framing.

### R13: A new conversation starts recall afresh

After `/clear` or `/compact`, nothing counts as told and the budget is whole.

### R14: Nothing is recalled where there is no auto memory

With the `memory-auto` row disabled, with no auto memory directory, and in a sub-agent, no memory is recalled and every message is answered as it is today.

### R15: `bh-02 trajectory` shows the person's words without the recalled text

### R16: A labelled set scores the word chooser, and its precision and recall are recorded

The set is invented messages and memories, each message with the memories it should recall, some with none. A test computes precision and recall over the set and fails when the numbers recorded in the memory plugin's README are not the ones computed. There is no pass mark.

### R17: The contracts and docs describe recall

`bh-02/CONTRACTS.md`, the memory plugin's README and `docs/bh-02/using/memory.md`.

### R18: `scripts/check` passes

## Design

The work lands in the intent's three parts: the broker, then the choosers and recall, then the scoring set.

### The broker (first part)

- `libs/bh-02-keys/src/bh_02_keys/keys.py` and its `__init__.py`: a commutative key `prefaces`.
- `bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/wiring.py`: a row component `prefaces` (`agent:prefaces`, a `Hooks` of functions, depending on nothing), injected by `loop`. `bh-02/app/src/bh_02/bh-02.toml` gains the row.
- The contract: `fn(said) -> str`, `said` being `{"message": str}`, the person's own words; `""` for nothing. It is called on `executor`. The loop sorts what the functions say, and one that raises is told in one line, as `asides_for` does.
- `loop.py`: `reply(message, *, typed: str = "")`. `message` is what the model reads, as today. `typed` is what the person typed, and only a non-empty one asks `prefaces`. `bh-02/plugins/chat-cordis-plugin/src/chat_cordis_plugin/chat.py` passes it. `subagents:parent` does not, which gives R3 for sub-agents.
- The user entry's content is the date, then changes in the instructions, then each preface, then the message. The entry keeps the prefaces alone in `prefaces`, left out when there are none, as `asides` is kept on a `tool` entry. No provider sends the field.
- The loop shows a note for each preface, its first line. The limit on the line shown (`_SHOWN`, 120 characters) rises to 400, so 5 names of 64 characters are never cut (R11).
- A reply stopped before the entry is appended keeps no preface, so nothing counts as told that the model never got.
- `bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py`: a child's `rows` include `prefaces`, so its loop has an empty broker of its own.

### The choosers and recall (second part)

- `bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/recall.py` (new): the pure functions (the two choosers, the cut, the framing, reading back what was told) and the `Recall` object that keeps a conversation's record.
- A key `recall_chooser`, bound by a row `memory:chooser` (in the plugin's `wiring.py`, `recall-chooser` in the layer). Its shape is `by_words(message, memories) -> names` and `by_paths(paths, memories) -> names`, a memory being its name, description and `paths`. A layer replaces the row. Once-only, the cap of 5, the cut, the budget and the framing are recall's, so a replaced chooser cannot break them.
- `by_words`: words are runs of letters and digits, lowercased, a name split at its hyphens. A content word is three characters or more and not in a short list of common words. `by_paths` uses `matches` from `rules.py`.
- `memory:auto` builds `Recall` and adds its two functions to `asides` and `prefaces`. It is the row that disappears when auto memory is disabled, that a child never has, and that depends on `transcript`, which gives R13 and R14 with no row of recall's own. It gains `memory` (for the project's root, `places()`), `asides`, `prefaces` and `recall_chooser` in what it injects.
- Memory files are read with `reading.read`, the auto memory directory their root, each time recall is asked, so a memory saved earlier in the conversation is seen.
- What was told is read from the transcript, from the `prefaces` of user entries and the `asides` of `tool` entries that open with `Recalled from memory:`. `Recall` also holds what it told beside results and is not yet in the transcript, so two calls of one input never tell a memory twice. There is no new record shape besides `prefaces`.
- The framing, one text per telling:

```
Recalled from memory: deploy-steps, prefers-tabs
(what R10 says)

deploy-steps:
> the memory's lines
(cut: the memory tool's read of "deploy-steps" gives the rest)
```

- `keeping.py`: `Save` and the tool's spec gain `paths`.
- `bh-02/app/src/bh_02/trajectory.py` takes an entry's prefaces out of the person's words, as it does the date. `bh-02/app/src/bh_02/testing.py`'s `_words` does the same.

### The scoring set (third part)

- `bh-02/plugins/memory-cordis-plugin/tests/recall_set.toml` (new) and `test_memory_recall_scores.py` (new). Precision is the share of recalled memories that were expected, recall the share of expected memories that were recalled, both over every pair in the set. The README records them with the missed and wrong cases.

### Also changed

`bh-02/CONTRACTS.md` (the `prefaces`, `recall_chooser`, `loop`, `memory` tool and message shapes), `bh-02/GLOSSARY.md`, the memory plugin's `README.md`, `docs/bh-02/using/memory.md`.

## How each constraint in the intent is met

| Constraint | Met by |
|---|---|
| The system prompt stays fixed for a conversation, so recalled memories are not added to it. | R1 and R4: they are told with the message or a result. The `system` sections are not changed. |
| Memories are written by the model, so recalled text must never be presented as instructions. | R10 and R12. See C1. |
| A resumed conversation is not told again what it was already told. | R7 and R9, from what the transcript's entries hold. |
| A composition with no file tool can still read the rest of a cut memory. | R8: the line names the `memory` tool, which `memory:auto` registers in every composition that recalls. |
| `asides` keeps meaning what is told beside a call's result and is not widened to the person's message. | R1: the message has `prefaces`. Path recall uses `asides` as it is. |

## Open questions from intent

The owner has not answered these. Each is carried with the recommendation the requirements above follow, so merging this spec accepts those recommendations unless it is changed first.

### Q1: Do the limits and behaviour taken from TASK-0070, beyond the owner's "yes", all still hold?
- answer: carried

To C2.

### Q2: What counts against the 60 KB, and what happens after `/clear` or `/compact`?
- answer: carried

To C3.

### Q3: Is there a limit on how many memories one message recalls?
- answer: carried

To C4.

### Q4: Which messages are matched against memories?
- answer: carried

To C5. The code settles one part: a sub-agent has no auto memory today.

### Q5: How good must the scores be, and what is a miss that justifies a model chooser?
- answer: carried

To C6.

### Q6: What goes in the labelled set, and what does it score?
- answer: carried

To C7.

### Q7: Must the new seam leave room for a chooser that answers slowly?
- answer: carried

To C8. The intent settles that the shipped choosers answer synchronously, not what a later one may do.

## Areas of concern

### C1: A `feedback` memory is a rule, and recall frames it as not an instruction
- owner: Bruk Habtu

A `feedback` memory holds a correction the person gave, with a "How to apply" line, so it is meant to be followed. The constraint says recalled text is never presented as instructions, and the model can write any memory, so both cannot hold in full. The framing may make the model weigh a correction less than it should. Proposed: keep the constraint as written for every type, and revisit if sessions show corrections ignored.

### C2: The limits taken from TASK-0070 were not in what the owner said yes to
- owner: Bruk Habtu

The cut at 200 lines or 4 KB, once a conversation, the framing, the note and the labelled set's recording come from the archived task. Recommendation: keep them all (R7, R8, R10, R11, R16).

### C3: What the budget counts and when it starts again
- owner: Bruk Habtu

Recommendation: the memory text after the cut, not the framing, kept across a resume and started afresh by `/clear` and `/compact` (R9, R13). Quote marks are framing, so what a request carries is somewhat over 60 KB.

### C4: The limit per message and the word cut-off are choices nobody made
- owner: Bruk Habtu

Recommendation: at most 5 per message (R2), and the same per result (R4). "Words match" is read as two shared content words, which is this spec's own choice: it misses a one-word match such as "tabs" alone for `prefers-tabs`. The scoring set shows what it misses.

### C5: Which messages are matched
- owner: Bruk Habtu

Recommendation: only what the person typed to the model, of two words or more (R2, R3). This needs the change to the `loop` contract (`typed`), since the message the loop is given today also carries `!` output.

### C6: No score says when a model chooser is wanted
- owner: Bruk Habtu

Recommendation: no threshold. Record precision, recall and the missed cases, and decide from them (R16).

### C7: The labelled set measures what its author thought of
- owner: Bruk Habtu

The repository is public, so messages and memories are invented. Recommendation: at least 30 messages, some of which should recall nothing, scoring the word chooser only, with the path chooser proved by tests. A set written by whoever writes the chooser will flatter it.

### C8: The seam has no room for a slow chooser
- owner: Bruk Habtu

Recommendation: synchronous only. A model or search chooser would then need a design for waiting, which is not built ahead of the need.

### C9: A memory the model has just saved or read can be recalled
- owner: Bruk Habtu

The intent says each memory is told at most once, and reading or saving one is not being told it, so recall may repeat text already in the conversation and spend budget on it. Proposed: leave it, since excluding them needs recall to read the `memory` tool's calls, and add that if it shows.
