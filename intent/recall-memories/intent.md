---
kind: intent
author: Bruk Habtu
---
# Intent: Recall the auto memories a message needs

## Problem

From TASK-0070 on the archived board (`archive/backlog/`), logged by the owner on 2026-10-10:

"bh-02 loads auto memory as Claude Code does at a conversation's start, the MEMORY.md index in the system prompt, and no more: a topic file reaches the model only if it opens it, and only with a tool that can. Claude Code also recalls".

As that task describes it, Claude Code picks the memory files a message needs and attaches them to the message. bh-02 does not. The task asks for "the auto memories a message needs, told with the person's message".

The owner was then asked whether to build it, and with what shape, and answered "yes" to this recommendation, which is not their own wording: "Yes, split in three: a separate broker for your message (not a widened asides), path and word choosers that answer synchronously, and a labelled scoring set. Use a 60 KB budget per conversation, and no model chooser until the scores show misses."

## Proposed outcome

The first three lines are the recommendation the owner accepted. The rest come from TASK-0070's description and acceptance criteria.

- The work is delivered in three parts: a broker of its own for what is told with the person's message (`asides` is not widened), the path and word choosers, and a labelled scoring set.
- Both shipped choosers, by path and by words, answer synchronously.
- Recall stops once a conversation has been told 60 KB of memories.
- No model chooser ships. One is considered only if the scores show misses.
- A message whose words match a memory's name or description has that memory told with it.
- A call that opens a file matching a memory's `paths` globs has that memory told with its result, and the memory tool's checks accept `paths`.
- Each memory is told at most once a conversation, a resumed conversation included.
- Each told memory is cut at 200 lines or 4 KB, with a line saying how to read the rest through the memory tool.
- Told memories are framed as background from when they were written, not as instructions.
- The person sees which memories were recalled.
- A layer can replace the chooser with a row of its own. The shipped choosers are plain functions with tests.
- A labelled set of messages, each with the memories it should recall, scores the shipped choosers' precision and recall, and the numbers are recorded.
- `bh-02/CONTRACTS.md`, the memory plugin's README and `docs/bh-02/using/memory.md` describe recall.
- `scripts/check` passes.

## Affected users and systems

- A person using bh-02 with auto memory, who sees what was recalled.
- The model, which is told the recalled memories.
- bh-02: the memory plugin and its `memory` tool, the agent loop and transcript, a new broker beside `asides`, `bh-02/CONTRACTS.md` and the memory docs.

## Constraints

- The system prompt stays fixed for a conversation, so recalled memories are not added to it.
- Memories are written by the model, so recalled text must never be presented as instructions.
- A resumed conversation is not told again what it was already told.
- A composition with no file tool can still read the rest of a cut memory.
- `asides` keeps meaning what is told beside a call's result and is not widened to the person's message.

## Open questions

### Q1: Do the limits and behaviour taken from TASK-0070, beyond the owner's "yes", all still hold?

The "yes" covers the three parts, synchronous path and word choosers, the 60 KB budget and no model chooser. Recommendation: yes, keep TASK-0070's acceptance criteria as written above, including the cut at 200 lines or 4 KB.

### Q2: What counts against the 60 KB, and what happens after `/clear` or `/compact`?

Recommendation: count the memory text as told, after the cut, and not the framing around it. A resumed conversation keeps what it has spent. `/clear` and `/compact` start the budget and the once-only record afresh.

### Q3: Is there a limit on how many memories one message recalls?

TASK-0070 says Claude Code returns up to 5 names. Recommendation: cap the word chooser at 5 per message.

### Q4: Which messages are matched against memories?

TASK-0070 says Claude Code recalls for each message of more than one word and skips sub-agents. bh-02's sub-agents have no auto memory today. Recommendation: match only what the person typed to the model, of more than one word. No recall for commands, `!` output or sub-agents.

### Q5: How good must the scores be, and what is a miss that justifies a model chooser?

The owner gave no number. Recommendation: set no threshold in advance. Record precision, recall and the missed cases, and let the owner decide from them whether to add a model chooser.

### Q6: What goes in the labelled set, and what does it score?

The repository is public. Recommendation: invented memories and messages only, never copied from a real memory directory. The set scores the word chooser, and the path chooser is proved by tests.

### Q7: Must the new seam leave room for a chooser that answers slowly?

Claude Code waits up to 2 s for its selector and lets a late answer join a later step. The accepted recommendation has the shipped choosers answer synchronously and says nothing about later ones. Recommendation: the seam is synchronous only, and waiting is designed if a model chooser is ever wanted.
