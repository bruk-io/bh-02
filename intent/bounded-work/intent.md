---
kind: intent
author: Bruk Habtu
---
# Intent: Bound long-running work

## Problem

The problem as the old board recorded it for the owner's question of 2026-10-14
(`archive/backlog/drafts`, DRAFT-0006):

"Nothing but Ctrl-C bounds most of a run."

- The main conversation's loop takes steps until the model answers, with no cap on steps or wall
  time (`max_nudges` only bounds broken turns).
- A python input has no timeout. The prompt only advises `timeout=` on subprocess calls, and
  Ctrl-C sends `KeyboardInterrupt`.
- A sub-agent stops at its type's steps (30 by default). A background one keeps running through
  Ctrl-C and ends only at its step limit, `/agents stop` or the session's end.
- Nothing caps spend.
- The parent model learns little of a running child. `agent_wait` gives finished reports and says
  only "still running" of the rest. A background child that finishes is never announced, so the
  parent hears of it only if it calls `agent_wait`, and not at all while its reply has ended. The
  person sees more (`/agents`, `bh-02 watch`, the status bar's "agents: N running").

On DRAFT-0006 the owner answered "yes" to this recommendation: "at a limit, ask rather than kill.
Start at 50 steps per reply, 10 minutes per input and 30 minutes per background child, all row
config. With nobody to answer, stop cleanly and say why. Tell the parent once through asides when
a child ends."

## Proposed outcome

- A reply that reaches 50 steps asks the person whether to keep going, instead of being killed or
  running on unasked.
- A python input that reaches 10 minutes asks in the same way.
- A background sub-agent that reaches 30 minutes asks in the same way.
- Each of the three limits is row config, and 50 steps, 10 minutes and 30 minutes are where they
  start.
- With nobody to answer, the work stops cleanly and says why it stopped.
- When a child ends, the parent is told once, through asides.

## Affected users and systems

- The person using bh-02.
- The parent model.
- The main reply, python inputs and background sub-agents.
- The rows whose config holds the limits, and asides.

## Constraints

The first line is what the owner said yes to. The rest come from the direction DRAFT-0006 records
the owner as having liked, "to be decided properly here".

- At the reply, python input or background sub-agent limit above, the person is asked before the
  work is stopped, when there is one to ask.
- A background child's report reaches the parent only through `agent_wait`, which keeps its "not
  instructions" framing.
- Telling the parent that a child ended starts no parent turn of its own.
- The system prompt stays fixed.

## Open questions

### Q1: When is there nobody to answer?

This covers a run with no person at all, and a person who is there but away from the screen.
Recommendation: "nobody" means there is no way to put the question to a person. A question shown on
a screen waits for its answer, and the work it is about does not go on while it waits.

### Q2: What does "yes, keep going" allow?

Recommendation: one more allowance of the same size, then ask again.

### Q3: What happens to a python input at its limit, and on "no"?

DRAFT-0006 also has "an input past its seconds gets `KeyboardInterrupt` and the model is told why,
so it splits the work rather than retrying". Recommendation: ask first, with the input still
running. On "no", or with nobody to answer, interrupt it that way and tell the model why.

### Q4: Does time spent waiting on the person count against a limit?

Recommendation: no. Time an approval or a limit's question is open is not counted.

### Q5: How do these limits sit with a sub-agent type's steps (30 by default)?

The owner gave a time limit for a background child, not a step limit. Recommendation: leave the
type's steps as they are, stopping the child as today, and add the 30 minutes beside them. The 50
steps are for the main conversation's reply only.

### Q6: Is a sub-agent that is not in the background bounded by time?

Recommendation: not by a limit of its own. Ctrl-C reaches it, and its type's steps and each of its
python inputs stay bounded.

### Q7: Are the defaults different for a local model?

Recommendation: no. Ship one set of numbers and let a layer or a `--patch` change them.

### Q8: Are tokens or spend limited too?

Recommendation: no, not in this intent. Count steps and time only, as the numbers above do.

### Q9: When is the parent told that a child ended?

The aside could go with any tool call, or only with the parent's own agent tools' calls, and the
parent may be idle. Recommendation: with the next call of any tool, and if the parent is idle, with
the person's next message.

### Q10: Does `agent_wait` say more about a child still running?

DRAFT-0006 proposed that it give what the child is doing, steps used of its limit, seconds running
and last tool. The owner's answer did not mention it. Recommendation: include it.

### Q11: How does this meet TASK-0086's deferred sub-agent work (tmux panes, project guidance)?

Recommendation: leave that work out of this intent.

### Q12: Is the parent told when a foreground child ends?

"When a child ends, the parent is told once" says "a child". A foreground `agent` call already
returns the child's report to the parent. Recommendation: no, the message through asides is for
background children only.
