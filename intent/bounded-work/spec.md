---
kind: spec
---
# Spec: Bound long-running work

The owner answered "yes" to the recommendation the intent quotes. He has not answered the intent's
open questions. Where a requirement rests on one, it takes the intent's recommendation (or says
where this spec proposes something else) and names the area of concern. Merging this spec accepts
those choices; to choose otherwise, change them before merging.

A **limit question** below is the question "keep going?" that bh-02 puts to the person when a limit
is reached.

## Requirements

### R1: The three limits are row config, and start at 50 steps, 600 seconds and 1800 seconds

The `loop` row holds the model steps of a reply (50), the `python` row the seconds of an input (600),
and the `agents` row the seconds of a background sub-agent (1800). A layer or a `--patch` changes
each, and 0 means no limit. (C11)

### R2: A reply of the main conversation asks before its 51st model step

After the 50th step's calls have been answered, and only if the reply would go on, the person is
asked. No further model step starts while the question is open. Every step counts, one the loop
feeds back (`max_nudges`) among them.

### R3: A yes gives one more allowance of the same size

At each of the three limits, yes means 50 more steps, 600 more seconds or 1800 more seconds, after
which the person is asked again. (C2)

### R4: A reply that is not allowed to go on ends cleanly and says why

On a no, or with nobody to answer, the reply ends. The person is shown that it stopped at its step
limit, and the limit's size. The transcript says so too, so the model reads it with the next request,
and the conversation goes on with the person's next message.

### R5: A python input asks at 600 seconds and keeps running while it is asked

If the input ends before the question is answered, the question is withdrawn and the input answers
as it would have. (C3)

### R6: A python input that is not allowed to go on is interrupted, and the model is told why

It gets `KeyboardInterrupt`. The call's result holds what it had printed, then that it reached its
time limit, was not allowed to go on, and that the work should be split, not run again as it was. The
namespace survives. An input that does not end within the python row's `grace` has its process
stopped, and the result says the variables are gone. (C3)

### R7: A background sub-agent asks at 1800 seconds

The question says which agent asks. Time waiting for a slot is not counted. While the question is
open the agent starts no new model step or call; a call already under way finishes. (C3)

### R8: A background sub-agent that is not allowed to go on ends and says why

It ends with its report saying it reached its time limit and holding what it had. `agent_wait`
returns that report, and its python process is ended with it.

### R9: Time a question is open is not counted against a time limit

This holds for approvals and limit questions, the time a question waits behind another included, and
for every input or background sub-agent the question holds up. A question a python input's
`tools.NAME(...)` call or a foreground sub-agent puts counts against neither the input nor the agent.
(C4)

### R10: A sub-agent keeps its type's steps, and a foreground one gets no time limit of its own

The main conversation's 50 steps do not apply to a sub-agent's reply: its type's `steps` (30 by
default) ends it as today, with no question. Its python inputs are bounded as R5 and R6 say, their
questions labelled with the agent. A foreground sub-agent called from a python input is within that
input's time. (C5)

### R11: Only a person can say yes to a limit question

The approval rule, `--no-jail` and any flag or file that allows calls unasked do not answer it. With
no way to put it to a person (the app has ended, a run with no app), the answer is no. A question
shown on the screen waits for its answer. (C1)

### R12: The parent is told once when a background sub-agent ends, as an aside

It is told with the result of the next call of any tool in the parent's conversation: the agent's
name and type, how it ended, and that `agent_wait` returns its report. It is told however the agent
ended. It is not told again if `agent_wait` already returned its report, or if the parent ended it
with `agent_stop`, since that result told it. (C7, C10)

### R13: An idle parent is told with the person's next message

If no call comes first, the same aside goes with the person's next message. Nothing starts a parent
reply or model step of its own. (C7)

### R14: The aside carries none of the child's report

It holds bh-02's own words and the agent's name and type. No text the child wrote, and no error
text, is in it.

### R15: `agent_wait` describes each sub-agent still running

For each, it gives what the agent is doing, the steps used of its type's limit, the seconds it has
run and the last tool it called. (C8)

### R16: The docs say what the limits are and how to change them

`CONTRACTS.md`, the glossary, the plugins' READMEs and the app's README say the above, and say that a
`--patch` override replaces a row's whole config, so a `loop` override keeps `requires`.

## Design

**Keeping time** (`libs/cordis-helpers/src/cordis_helpers/allowance.py` (new), re-exported by
`__init__.py`). Both the loop and the agents row time work and leave out time a question is open
(R9), and neither may import the other. An allowance is a count of seconds that can be paused. The
allowances a piece of work is under travel with its asyncio context (a context variable), and whoever
puts a question pauses all of them until it is answered: the loop's asker, the extensions host, the
agents row's own questions and the children's `asker`. A foreground child runs in the parent call's
context, so its questions pause the parent's input. A background run starts with none of the parent
call's allowances. No new key, so nothing reloads.

**The reply** (`bh-02/plugins/agent-cordis-plugin/src/agent_cordis_plugin/loop.py`, `wiring.py`).
`LoopConfig` gains `max_steps`, default 50. The loop counts steps in a reply and puts the limit
question through `output.confirm` directly, never through `approval` (R11). The question is
`{"name": "limit", "title": ..., "lines": ..., "input": ...}`, so the ui draws it as it draws any
question and a run with no app can tell it from a call. A refusal appends an assistant entry that
says so, as a stopped step does, then yields a note and a stop with reason `limit` (R4).

**A call's time** (`loop.py`, `tools.py` in the same package;
`bh-02/plugins/python-cordis-plugin/src/python_cordis_plugin/wiring.py`, `client.py`).
`PythonProcessConfig` gains `seconds`, default 600. A tool may register a limit in seconds and a way
to ask its running call to end. Only `python` does. The loop times such a call, since it runs it and
has `output`, so the python row gains no dependency and a new ui still keeps the namespace. At the
limit the loop puts the question beside the running call (R5). On a no it asks the tool to end:
the python process sends the interrupt it sends for Ctrl-C and lets the input answer as usual, so
what it printed is kept, and stops the process after `grace` if it does not end (R6). The loop adds
why to the result.

**Sub-agents** (`bh-02/plugins/subagents-cordis-plugin/src/subagents_cordis_plugin/agents.py`,
`child.py`, `wiring.py`). `AgentsConfig` gains `background_seconds`, default 1800. A background run
is timed from when it has its slot. At the limit the run asks through the parent's `output`, labelled
with the agent. The child's events are pulled by the run, so it holds them at the next one until the
answer (R7). A no ends the reply and frames the report with why (R8). `child_rows` sets the copied
loop row's `max_steps` to 0 (R10); the copied python row keeps its `seconds`. `/agents stop` and
the agent's end withdraw its open question.

**Telling the parent** (`agents.py`, `wiring.py`; `loop.py`). The agents row injects `asides` and
adds one function that hands over, once, the background runs that have ended and not been told (R12,
R14). `agent_wait` and `agent_stop` mark what their results told. The loop also calls the `asides`
functions before it writes the person's message, with an empty `name`, `input`, `result` and
`touched`, and puts what they say on that message (R13). A function with something to say only about
a call says nothing then; `CONTRACTS.md` changes with the shape.

**`agent_wait`** (`agents.py`, `child.py`). The running child already keeps what it is doing. It also
keeps its step count, its start and its last tool, and `waited` words them (R15).

**Not changed.** The `agents` section of the system prompt, the approval rule, the runners, the
sub-agent types and `max_nudges`. Nothing about a limit or an ended agent goes into the prompt.

**Proof.** Unit tests for the allowance (with a fake clock), the step count and the wording. Wiring
tests with the fake models in `bh_02.testing` for each limit answered yes, answered no and with
nobody to answer, a question left open past a limit, and the aside told once, after a call and on a
message. A test in the python plugin that interrupts a real input at a small limit and reads the
namespace afterwards.

## How each constraint in the intent is met

| Constraint | Met by |
|---|---|
| At the reply, python input or background sub-agent limit above, the person is asked before the work is stopped, when there is one to ask. | R2, R5, R7; R4, R6, R8 stop only after a no or with nobody to ask. |
| A background child's report reaches the parent only through `agent_wait`, which keeps its "not instructions" framing. | R14, R8: the aside holds no report, and `agent_wait` is unchanged in how it frames one. |
| Telling the parent that a child ended starts no parent turn of its own. | R13. |
| The system prompt stays fixed. | The design's "Not changed": the notice goes by asides (R12, R13) and no section changes. |

## Open questions from intent

### Q1: When is there nobody to answer?
- answer: carried

Carried to C1 and C3. R11 takes the recommendation.

### Q2: What does "yes, keep going" allow?
- answer: carried

Carried to C2. R3 takes the recommendation.

### Q3: What happens to a python input at its limit, and on "no"?
- answer: carried

Carried to C3. R5 and R6 take the recommendation.

### Q4: Does time spent waiting on the person count against a limit?
- answer: carried

Carried to C4. R9 takes the recommendation.

### Q5: How do these limits sit with a sub-agent type's steps (30 by default)?
- answer: carried

Carried to C5. R10 takes the recommendation.

### Q6: Is a sub-agent that is not in the background bounded by time?
- answer: carried

Carried to C5. R10 takes the recommendation.

### Q7: Are the defaults different for a local model?
- answer: carried

Carried to C6. R1 takes the recommendation: one set of numbers.

### Q8: Are tokens or spend limited too?
- answer: carried

Carried to C6. No requirement limits them, as recommended.

### Q9: When is the parent told that a child ended?
- answer: carried

Carried to C7. R12 and R13 take the recommendation.

### Q10: Does `agent_wait` say more about a child still running?
- answer: carried

Carried to C8. R15 takes the recommendation.

### Q11: How does this meet TASK-0086's deferred sub-agent work (tmux panes, project guidance)?
- answer: carried

Carried to C9.

### Q12: Is the parent told when a foreground child ends?
- answer: carried

Carried to C7. R12 takes the recommendation: background sub-agents only.

## Areas of concern

### C1: A flag that answers yes to every question would remove the limits
- owner: Bruk Habtu

The headless-mode spec (proposed, not yet merged) has `--allow-all` answer yes to every question the
app would have asked. A limit question answered that way repeats forever, against the intent's "with
nobody to answer, the work stops cleanly". Both cannot hold if a limit question is one of those
questions. Recommendation: it is not: `--allow-all` allows calls and never extends a limit (R11).
Whichever of the two is built second makes that so. An unattended run that needs longer raises the
limits with `--patch`.

### C2: A repeated yes can be given without looking
- owner: Bruk Habtu

Each yes buys one more allowance, so a long task asks again and again, and there is no "stop asking".
Recommendation: one allowance at a time; a person who wants longer raises the row's number.

### C3: "The work does not go on" and "the input still running" cannot both be true of a python input
- owner: Bruk Habtu

Q1's recommendation says the work a question is about does not go on while it waits. Q3's says to
ask with the input still running. A running input can't be paused through the runner, only
interrupted. The same holds for a sub-agent's call already under way. Recommendation: the reply and
a sub-agent start nothing new while asked, and a running input or call carries on (R5, R7). The cost
is that an input asked about while nobody is at the screen runs on until someone answers, and a
background agent asked about holds one of the `max_running` slots until then.

### C4: Leaving questions out of the count makes the limits depend on who is asking
- owner: Bruk Habtu

A limit then bounds working time, not wall time, and under `--no-jail` a run can last far longer than
the numbers suggest. Recommendation: do not count it (R9).

### C5: Sub-agents are bounded two ways, and a foreground one only in steps
- owner: Bruk Habtu

A type's steps end a child without a question, while the main reply asks. A foreground child with
slow steps has no time limit of its own, and one called from a python input can be interrupted with
that input. Recommendation: accept both (R10).

### C6: One set of numbers, and no limit on spend
- owner: Bruk Habtu

A local model may need more steps or longer than a hosted one, and 50 expensive steps are not
stopped by cost. Recommendation: one set of numbers, changed by a layer or `--patch`; count steps
and time only.

### C7: The parent may hear late, or about a child it no longer cares about
- owner: Bruk Habtu

An aside waits for a tool call or the person's message, so an idle parent hears nothing until the
person writes. Foreground children are not announced, since their call returns the report.
Recommendation: as R12 and R13 say.

### C8: `agent_wait` doing more was not in what the owner said yes to
- owner: Bruk Habtu

R15 adds to the intent's outcomes. It comes from the draft's direction and Q10's recommendation.
Recommendation: keep it; it can be dropped without touching another requirement.

### C9: The deferred sub-agent work is left alone
- owner: Bruk Habtu

TASK-0086's tmux panes and project guidance could show a long-running child to the person.
Recommendation: leave them out of this intent.

### C10: A reload of the agents row loses notices not yet told
- owner: Bruk Habtu

`/clear`, `/model` and `/restart agents` end every sub-agent and drop what the row holds. After
`/model` or `/restart agents` the conversation goes on, and the parent is never told that those
children ended, against "when a child ends, the parent is told once". Recommendation: accept it:
the person asked for the reload and is shown the note that each child was ended. To meet it instead,
the pending notices would need a row that does not reload.

### C11: Turning a limit off was not asked for
- owner: Bruk Habtu

R1 lets 0 mean no limit. The design needs it for a sub-agent's loop (R10), and a person can use it
too. Recommendation: allow it in config; the shipped layer keeps the three numbers.
