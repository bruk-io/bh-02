---
kind: task
step: 1
delivers: [R1, R3, R15, R18]
size: 5
---
# Task: Add the prefaces broker, told with the person's message

## What to build

Step 1 of `intent/recall-memories/plan.md`, whole: a new broker, `prefaces`, whose functions' answers the loop tells the model with the person's message. Nothing adds to it yet, so bh-02 behaves as before. Read `spec.md`'s design, "The broker (first part)", and `bh-02/CLAUDE.md` first. Paths below: `agent/` is `bh-02/plugins/agent-cordis-plugin/`, `memory/` is `bh-02/plugins/memory-cordis-plugin/`, and likewise for `chat/` and `subagents/`.

- Key: `PREFACES: Key[Any] = Key("prefaces", commutative=True)` beside `ASIDES` in `libs/bh-02-keys/src/bh_02_keys/keys.py`, exported from its `__init__.py`.
- Row: a component `prefaces(ctx, config)` in `agent/src/agent_cordis_plugin/wiring.py`, setting a `Hooks` as `asides` does and depending on nothing. `loop` gains `PREFACES` in `inject` and passes it to `LoopModel`. Export it from the plugin's `__init__.py`. Add `id = "prefaces"`, `use = "agent:prefaces"` to `bh-02/app/src/bh_02/bh-02.toml`.
- Loop (`agent/src/agent_cordis_plugin/loop.py`):
  - A `Prefaces` protocol: an iterable of `fn(said) -> str`, `said` being `{"message": str}`, `""` for nothing. `LoopModel(..., prefaces=None)`.
  - `reply(message, *, typed: str = "")`, passed on to `_reply`. `message` is what the model reads; `typed` is what the person typed, and only a non-empty one asks the functions. They are asked on `executor` through the same guard and sorting as `asides_for` (make its body serve both, the failure line naming the broker). Ask inside the existing `try` around `_offer` and `_told`, so a reply stopped there goes to `_unanswered` with no preface.
  - `_asked` takes the prefaces. The user entry's content is the date, the instruction changes, each preface, then the message, a blank line between. The entry keeps the prefaces alone in `prefaces`, left out when there are none. No provider sends the field.
  - After the entry is appended, a note for each preface: `told the model with your message: ` and its first line. Raise `_SHOWN` from 120 to 400.
- Chat (`chat/src/chat_cordis_plugin/chat.py`): the `Loop` protocol's `reply` gains `*, typed: str = ""`; `converse` calls `loop.reply(told, typed=message)`. `told` still carries `!` output; `typed` is the line alone.
- Every other loop takes the keyword: `Echo` and `Angry` in `chat_cordis_plugin/testing.py`, the fakes in `chat/tests/test_chat.py`, the loops in `bh-02/app/src/bh_02/testing.py`, `bh-02/app/tests/conftest.py` and `test_booting.py`.
- Sub-agents: add `"prefaces"` to `AgentsConfig.rows` in `subagents/src/subagents_cordis_plugin/agents.py`, so a child's loop has an empty broker of its own. `agents.py` keeps calling `reply(prompt)` with no `typed`. Add the row to `_KEPT` and `_rows` in `subagents/tests/test_agents_wiring.py` and to the parent entries in `test_agents_child.py`.
- Readers of a user entry: `_message` in `bh-02/app/src/bh_02/trajectory.py` removes each of the entry's `prefaces` (with its blank line) after the date, and `_Entry` gains `prefaces: list[str]`; `_words` in `bh_02/testing.py` does the same.
- Test compositions that boot `agent:loop` need the row too: `memory/tests/test_memory_tool_composition.py`, and `PREFACES: Hooks()` in `agent/tests/test_agent_wiring.py`.
- Words: `bh-02/CONTRACTS.md` (the `prefaces` broker, `loop`'s `typed`, the `prefaces` field of `message`, the list of brokers), `bh-02/GLOSSARY.md`, the agent plugin's README, `bh-02/app/README.md` (its rows table, dependency map and the sub-agents' rows), the subagents README, `docs/bh-02/how-it-works/rows-and-layers.md`.

`asides` keeps its shape and its meaning.

It is a 5 because it changes the `loop` contract and the shape of a user entry, which many callers, fakes and test compositions take: several moving parts, with a clear approach. It is not split: the keyword, the row in every composition and the sub-agents' rows have to land together for a loop to come up.

The pull request says that a layer listing its own `agents` `rows` without `prefaces` leaves its sub-agents' loop unstarted.

## Done when

- A function added to `prefaces` has its text on the user entry's content, after the date and instruction changes and before the message, and in the entry's `prefaces`; with nothing said the entry has no `prefaces`.
- A function that raises is told in one line naming `prefaces`, and the reply goes on.
- A reply with no `typed`, and the loop's own fed-back nudge, ask no preface.
- With `!` output held, `converse` passes the typed line alone as `typed`, and a command reaches no loop.
- The note for an aside or a preface holds all of 5 names of 64 characters.
- The `prefaces` row binds the broker and `asides` is unchanged.
- `bh-02 trajectory` shows the person's words alone for an entry with a date and prefaces.
- A sub-agent's loop comes up with a `prefaces` of its own.
- The documents listed under Words describe the broker.
- `scripts/check` passes.
