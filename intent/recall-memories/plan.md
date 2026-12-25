---
kind: plan
---
# Plan: Recall the auto memories a message needs

## Files that change

- libs/bh-02-keys/src/bh_02_keys/keys.py
- libs/bh-02-keys/src/bh_02_keys/__init__.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/wiring.py
- bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/__init__.py
- bh-02/plugins/agent-cordis-plugin/tests/test_loop.py
- bh-02/plugins/agent-cordis-plugin/tests/test_agent_wiring.py
- bh-02/plugins/agent-cordis-plugin/README.md
- bh-02/plugins/chat-cordis-plugin/src/chat_cordis_plugin/chat.py
- bh-02/plugins/chat-cordis-plugin/src/chat_cordis_plugin/testing.py
- bh-02/plugins/chat-cordis-plugin/tests/test_chat.py
- bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_child.py
- bh-02/plugins/subagents-cordis-plugin/tests/test_agents_wiring.py
- bh-02/plugins/subagents-cordis-plugin/README.md
- bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/recall.py (new)
- bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/keeping.py
- bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/wiring.py
- bh-02/plugins/memory-cordis-plugin/src/memory_cordis_plugin/__init__.py
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_recall.py (new)
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_keeping.py
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_tool_composition.py
- bh-02/plugins/memory-cordis-plugin/tests/recall_set.toml (new)
- bh-02/plugins/memory-cordis-plugin/tests/test_memory_recall_scores.py (new)
- bh-02/plugins/memory-cordis-plugin/README.md
- bh-02/app/src/bh_02/bh-02.toml
- bh-02/app/src/bh_02/trajectory.py
- bh-02/app/src/bh_02/testing.py
- bh-02/app/tests/conftest.py
- bh-02/app/tests/test_booting.py
- bh-02/app/tests/test_trajectory.py
- bh-02/app/README.md
- bh-02/CONTRACTS.md
- bh-02/GLOSSARY.md
- docs/bh-02/using/memory.md
- docs/bh-02/how-it-works/prompt-and-asides.md
- docs/bh-02/how-it-works/rows-and-layers.md
- pyproject.toml

## Order of work

Each step is one pull request and leaves `scripts/check` green. Step 1 is the intent's first part, steps 2 and 3 its second, step 4 its third. A step writes the contracts and the plugin READMEs for what it adds.

### Step 1: The broker for what is told with the person's message
- delivers: R1, R3, R15, R18

Nothing adds to the broker yet, so bh-02 behaves as before.

- Key: add `PREFACES: Key[Any] = Key("prefaces", commutative=True)` in `keys.py`, beside `ASIDES`, and export it.
- Row: add `prefaces(ctx, config)` to the agent plugin's `wiring.py`, setting `Hooks` as `asides` does; `loop` gains `PREFACES` in `inject` and passes it to `LoopModel`. Export the component. Add `id = "prefaces"`, `use = "agent:prefaces"` to `bh-02.toml`.
- Loop (`loop.py`):
  - A `Prefaces` protocol (iterable of `fn(said) -> str`, `said` being `{"message": str}`), and `LoopModel(..., prefaces=None)`.
  - `reply(message, *, typed="")`, passed on to `_reply`. When `typed` is not empty, the functions are asked on `executor` through the same guard and sorting as `asides_for` (make its body serve both, the failure line naming the broker). Ask inside the existing `try` around `_offer` and `_told`, so a reply stopped there goes to `_unanswered` with no preface.
  - `_asked` takes the prefaces: content is the date, the instruction changes, each preface, then the message, a blank line between. The entry has `prefaces` only when there are some.
  - After the entry is appended, yield a note for each preface, `told the model with your message: ` and its first line. Raise `_SHOWN` from 120 to 400.
- Chat (`chat.py`): `Loop.reply` gains `*, typed: str = ""`; `converse` calls `loop.reply(told, typed=message)`. `told` still carries `!` output; `typed` is the line alone.
- Every other `loop` takes the keyword: `Echo` and `Angry` in the chat plugin's `testing.py`, the fakes in `test_chat.py`, the loops in `bh_02/testing.py`, `app/tests/conftest.py` and `test_booting.py`.
- Sub-agents: add `"prefaces"` to `AgentsConfig.rows` in `agents.py`. `agents.py` keeps calling `reply(prompt)`. Add the row to `_KEPT` and `_rows` in `test_agents_wiring.py` and to the parent entries in `test_agents_child.py`.
- Readers of a user entry: `_message` in `trajectory.py` removes each of the entry's `prefaces` (with its blank line) after the date, and `_Entry` gains `prefaces: list[str]`; `_words` in `bh_02/testing.py` does the same.
- Compositions in tests that boot `agent:loop` need the row too: `test_memory_tool_composition.py`, and `PREFACES: Hooks()` in `test_agent_wiring.py`.
- Words: `CONTRACTS.md` (the `prefaces` broker, `loop`'s `typed`, the `prefaces` field of `message`, the list of brokers), `GLOSSARY.md`, the agent plugin's README, `app/README.md` (its rows table, dependency map and the sub-agents' rows), the subagents README, `rows-and-layers.md`.

### Step 2: The `memory` tool saves `paths`
- delivers: R5

- `keeping.py`: `MEMORY` gains `paths` (an array of strings, described as globs from the project's root, used by `save`). `Save` gains `paths: tuple[str, ...] = ()`. `_saved` refuses a value that is not a list of text, an empty or blank pattern and a pattern of more than one line, each saying what to fix. `topic_text` writes `paths:` and one `  - "PATTERN"` line each, only when there are any, so `rules.frontmatter` reads them back.
- `directory.py` needs no change: a refusal is returned before it is reached.
- Words: the `memory` tool's shape in `CONTRACTS.md`, the memory plugin's README.

### Step 3: Recall, by words and by path
- delivers: R2, R4, R6, R7, R8, R9, R10, R11, R12, R13, R14

Depends on steps 1 and 2.

- `recall.py`, pure functions first:
  - `by_words(message, memories)` and `by_paths(paths, memories)`, a memory being a mapping of `name`, `description` and `paths`, each returning names in order. `by_words` follows the spec's words and content words and R2's count and order, and returns nothing for a message of one word. `by_paths` takes paths from the project's root and uses `rules.matches`.
  - the cut (200 lines or 4,096 bytes, at a whole line where one fits, never splitting a character), the framing of the spec's design, and the reading back of a framed text into names told and bytes spent. Strip a memory's text before quoting it: `asides_for` strips what a function says, and the count read back must not change with that.
  - reading back looks only at texts that open with `Recalled from memory:`, in the `prefaces` of user entries and the `asides` of `tool` entries.
- `recall.py`, the `Recall` object, given the directory, the project's root (`memory.places()`), the chooser and the transcript:
  - it lists the directory through `host_paths.directory_beneath`, keeps the names that are slugs of 64 characters at most other than `MEMORY.md` (add a public check in `keeping.py` for this, since `_SLUG` is private), reads each with `reading.read(path, [path], directory)`, and skips one that raises. It takes `description` and `paths` from `rules.frontmatter`, and tells the text after the frontmatter. It reads afresh on every call.
  - its `preface(said)` and `aside(call)` hand the chooser only memories not yet told, ignore a returned name it did not offer, keep the first 5, and add each while it fits in what is left of 61,440 bytes.
  - `aside` also keeps what it told and the transcript does not hold yet; `preface` keeps nothing.
- Key `RECALL_CHOOSER = Key("recall_chooser")` in `keys.py`. In the memory plugin's `wiring.py`, a component `chooser` binds it to a value with the two functions; `auto` adds `MEMORY`, `ASIDES`, `PREFACES` and `RECALL_CHOOSER` to `inject`, declares a Protocol for the chooser and, when `host.auto_memory` is set, builds `Recall` and yields `prefaces.add(...)` and `asides.add(...)`. Add `id = "recall-chooser"`, `use = "memory:chooser"` to `bh-02.toml`, and export the new names from `__init__.py`.
- `pyproject.toml`: add `memory_cordis_plugin.recall:Recall.*`, and any other function there that reads a file, to the `no-impure-functions` budget, each with why.
- `test_memory_tool_composition.py`: its rows gain `memory:files` (with a `home` and `managed` of the test's own), `commands:registry` and `memory:chooser`, without which `memory:auto` never comes up. The same for the compositions in `test_agents_wiring.py` that expect the parent's `memory` tool.
- Words: `CONTRACTS.md` (`recall_chooser` and the framed text), `GLOSSARY.md`, the memory plugin's README, `docs/bh-02/using/memory.md`, `prompt-and-asides.md`, `app/README.md`.

### Step 4: The labelled set and its scores
- delivers: R16, R17

Depends on step 3.

- `recall_set.toml`: invented memories (name and description) and at least 30 invented messages, each with the names it should recall, several with none. Write the messages as a person would ask, before looking at which of them `by_words` gets right.
- `test_memory_recall_scores.py`: runs `by_words` over each message against all the set's memories, computes precision and recall over every pair, and compares the numbers, to two decimals, with those in the memory plugin's README.
- README: the two numbers, and each missed and wrong case.
- Last read of `CONTRACTS.md`, the memory README and `docs/bh-02/using/memory.md` against what was built.

## Risks

- Step 3 is the riskiest. The record of what was told is read back from framed text, so the framing and the reader must be exact inverses (C3); a change to one without the other resets or overspends the budget on resume. A round-trip test over awkward texts (blank lines, `>` at a line's start, a line reading `Recalled from memory:`) covers it.
- A memory is text the model wrote, placed in the person's message (C1). R10's quoting of every line is what keeps it from ending the framing.
- `memory:auto` now depends on `memory`, `asides`, `prefaces` and `recall_chooser`. A layer that disables the `memory` row also loses auto memory (see the first open question). A change to the `memory` or `recall-chooser` row mid-session restarts `memory:auto`, which reads `MEMORY.md` again.
- A layer that lists its own `agents` `rows` without `prefaces` leaves its sub-agents' loop unstarted after step 1. There is no compatibility to keep; the pull request says so.
- A call stopped while a call it made through `tools` had been told a memory keeps that memory marked as told until the conversation restarts, as on-touch does today. The 5 per result is per ask of `asides`, so calls made through `tools` that open files could add up to more on one result.
- Recall reads every memory file on each message and on each call that opened a file, on `executor`. It does not block the app, but a directory with very many memories slows each step.
- The word chooser misses a match of one word (C4), and the set is written by whoever writes the chooser (C7). No score says when a model chooser is wanted (C6).
- There is no waiting for a slow chooser (C8), and a memory the model just read or saved can be recalled (C9).

## Proof

- R1: `test_loop.py`: a function added to `prefaces` has its text on the user entry's content and in `prefaces`; one that raises is told in one line; `test_agent_wiring.py`: the row binds the broker and `asides` is unchanged.
- R2: `test_memory_recall.py`: `by_words` on two shared words, one shared word, a one-word message, a repeated word, six matches and ties; `test_memory_tool_composition.py`: a matching message has the memory's text on it.
- R3: `test_chat.py`: `typed` is the line alone when `!` output is held, and a command reaches no loop; `test_loop.py`: a reply with no `typed`, and the fed-back nudge, ask no preface; `test_agents_wiring.py`: a child's prompt and mail recall nothing.
- R4: `test_memory_recall.py`: `by_paths` with braces, a pattern with no `/`, a file outside the project and six matches; `test_memory_tool_composition.py`: a call whose `touched` matches has the memory in its `asides`.
- R5: `test_memory_keeping.py`: a save with `paths` reads back through `rules.frontmatter`; each refusal writes nothing; a save without `paths` writes none.
- R6: `test_memory_tool_composition.py`: a row of the test's own bound at `recall-chooser` decides what is told, and the cap and once-only still hold when it repeats and invents names.
- R7: `test_memory_recall.py`: told by words then by path, by two calls before either is in the transcript, and by a `Recall` built over a transcript that already holds it.
- R8: `test_memory_recall.py`: 201 short lines, one line over 4 KB, a multi-byte character at the limit; the cut line names `memory`'s `read` and the name.
- R9: `test_memory_recall.py`: memories up to 61,440 bytes are told, the next that does not fit is not, and a new `Recall` over the same entries has spent the same.
- R10: `test_memory_recall.py`: the framed text's head, every memory line starting `>`, and a memory holding the framing's own lines read back as one memory.
- R11: `test_loop.py`: a note for a preface and for an aside holds all of 5 names of 64 characters.
- R12: `test_memory_recall.py`: a symlink, a hard link, `MEMORY.md`, a non-slug name, a 65-character name and a subdirectory are none of them told or named.
- R13: `test_memory_tool_composition.py`: after the `memory-auto` row is revised over an empty transcript, a memory is told again.
- R14: `test_memory_tool_composition.py`: with no `memory-auto` row and with no directory, the user entry has no `prefaces`; `test_agents_wiring.py`: a child recalls none.
- R15: `test_trajectory.py`: an entry with a date and prefaces shows the person's words alone.
- R16: `uv run pytest bh-02/plugins/memory-cordis-plugin/tests/test_memory_recall_scores.py` passes, and fails after a number in the README is changed.
- R17: the owner reads the three documents in the diff; `scripts/check` builds the docs site strictly.
- R18: `scripts/check` prints every step ok on each pull request.

## Open questions

The owner has not been asked these. Each carries a recommendation, which the steps above follow.

- **Should disabling the `memory` row also turn auto memory off?** The spec's design has `memory:auto` depend on `memory` for the project's root, which does this. Recommendation: accept it and say so in the docs. Keeping the two apart would need another way to the root that honours the `memory` row's `root`.
- **Should `bh-02/CLAUDE.md` list `prefaces` among the brokers?** Its list of commutative brokers will be incomplete after step 1, and the spec does not name the file. Recommendation: yes, a one-word edit in step 1's pull request if the owner wants it. It is not in the files above.
