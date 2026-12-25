---
kind: spec
---
# Spec: Run a task with nobody at the keyboard, with an explicit approval policy

The intent's author has not answered most of its open questions. Where a requirement rests on one,
it takes the recommendation and names the area of concern. Merging this spec accepts those
recommendations; to choose otherwise, change them before merging.

## Requirements

### R1: `bh-02 run` runs one task without the app and exits

`bh-02 run [TASK]` starts the composition with no Textual app, sends the task as one message,
lets the loop work until the model answers, and exits. It reads nothing from the person after the
task. It works with no terminal (standard input, output and error all pipes).

### R2: The task comes from the argument, or else from standard input

With no argument, all of standard input is the task. No argument with standard input a terminal,
or an empty task, is a usage error said before a session is made. (C2)

### R3: The task reaches the model as written

A task that starts with `/` or `!` is sent to the model. It is never run as a command, so text
piped in can't run a shell command as the person.

### R4: Without the person's flag, anything the app would ask about is refused

That covers each call the approval rule does not let run unasked, each extension load it would ask
about, and a sub-agent's start past the session's budget or on a model other than its type's. The
run goes on. (C1)

### R5: `--allow-all` allows everything the app would have asked about

The flag is off by default. With it, every such question in the run, a sub-agent's included, is
answered yes. (C1)

### R6: Only the command line allows

No file (layer, `--patch`, `session.toml`, models file, project file) and no environment variable
turns the allowance on. It is not saved with the session, so a later run of the same session needs
the flag again.

### R7: With or without the flag, the approval rule decides what needs asking

A call the rule lets run unasked in the app runs unasked in a headless run. A call it would ask
about runs only through R5.

### R8: The model is told a refusal is the run's, not a person's

What answers a refused call, sub-agent start or extension load says that this run has nobody to
ask and did not allow it. It does not say the person said no, or tell the model to ask them.

### R9: Every refusal is reported at the end

Before the process exits, standard error lists what was refused (each call's title, the agent that
asked if it was a sub-agent's). It lists them however the run ends, short of the process being
killed. A run with no refusal prints no list.

### R10: Standard output holds the final answer and nothing else

The text of the step that answered goes to standard output. Notices, row failures, refusals,
errors, the jail's notices and the session's closing line go to standard error. A run that gets no
answer writes nothing to standard output. (C2)

### R11: The exit status says whether the model answered

Zero only when the reply ended `answered`. Non-zero when there is no usable model or credential,
the composition does not start, the runner refuses, the model fails, the reply ends for any other
reason, or the run is interrupted (Ctrl-C or SIGTERM). A refusal alone does not make it non-zero.
(C3)

### R12: A headless run is a session

It is saved like any other: `bh-02 sessions` lists it, `bh-02 --resume` opens it in the app with
the conversation drawn, `bh-02 trajectory` reads it, and `scripts/model-friction` reads it and
counts its refusals. (C4)

### R13: The run waits for its sub-agents, then ends what else it started

After the answer, the process does not exit while a sub-agent runs. It then unwinds the rows as
closing the app does. (C5)

### R14: The group's options hold for a headless run

`--model`, `--patch`, `--trace`, `--no-jail` and `--resume` mean what they mean for the app. On a
Mac, `bh-02 run` without `--no-jail` fails and says why.

### R15: The docs say how to run headless and what it allows

The app's README, the jail and approval page, `CONTRACTS.md` and the glossary say the above, and
say plainly that `--no-jail --allow-all` runs the model's code with the person's permissions and
nothing asked.

## Design

**Command** (`bh-02/app/src/bh_02/cli.py`). `run` is a subcommand of the `bh-02` group, so the
group's options come before it (`bh-02 --no-jail run --allow-all "..."`). The group returns early
for a subcommand today, so the session and boot steps it does for the app are shared by both
paths. `_launch` turns `KeyboardInterrupt` into exit status 0 today; a headless run must not (R11),
and needs SIGTERM handled the same way.

**A row in place of the ui** (`bh-02/plugins/tui-cordis-plugin/src/tui_cordis_plugin/headless.py`
(new), and `wiring.py` in the same package). `run` passes `run()` overrides that change what the
`ui` row uses to a component that binds `input`, `output` and `frame` with no app. Overrides are
composed after every layer and `--patch` file, so their config wins (R6). The task, the allow flag
and the history path are that row's config, held in memory and never written to `session.toml`.
The history path needs a public way to get it from `bh_02/sessions.py`. It lives in the tui plugin
because that package already may touch the terminal and owns `History`, so no gate is loosened and
a resumed session draws the headless conversation (R12).

- `input.read()` gives the task once. On the next call it waits for sub-agents (below), writes the
  refusal list, then returns `None` if the reply ended `answered`, and otherwise raises a
  recoverable failure. That reaches the command through the chat row's `done`, which `_launch`
  already turns into exit status 1 (R11). No new seam is needed for the status.
- `output.show()` keeps the text since the last tool call or stop, writes it to standard output
  when a stop says `answered`, writes notes and stop reasons to standard error, and one line for
  each call so a long run shows progress. It records the same history entries the app records.
- `output.confirm()` returns the allow flag, and keeps what it refused (R4, R5, R9). This is the
  one place the policy is. The askers and the approval rule keep their logic (R7). Sub-agents
  reach it through `asker` as they do now.
- `output.notice()` and `lifecycle` failures go to standard error.
- `frame` takes pushes and shows nothing, so the status, grades, palette and extensions rows start
  as they are.

**Waiting for sub-agents.** The `ui` row can't depend on `roster`, because the agents row depends
on `output`. A second component (new) in the same plugin depends on `roster` and `frame` and hands
the roster to the headless frame. The headless override adds its row. `input.read()` waits until
`running()` is zero (R13). A background sub-agent's report that the model did not wait for is not
sent back to the model; its effects and its event log remain.

**The task is never a command** (`chat_cordis_plugin/chat.py`, `wiring.py`). `chat:converse` takes
a setting that sends every line to the model. The headless overrides set it (R3).

**Refusal wording** (`agent_cordis_plugin/loop.py`, `subagents_cordis_plugin/child.py`,
`agents.py`, `extensions_cordis_plugin/host.py`). Today the three askers say the person said no.
`output` gains the reason a no is a no, which each asker puts in what it tells the model; a
sub-agent's `output` passes on its parent's. The app keeps today's words. `CONTRACTS.md` changes
with the shape, and `scripts/model-friction`, which finds refusals by their first words, learns the
new ones (R8, R12).

**Not changed.** `runner:approval`, the runners, the models row and the `host` row. A headless run
reads its model key as the app does. A `--patch` file can still replace the approval row, as it can
for the app: it is something the person names on the command line. No benchmark code.

**Proof.** Unit tests for the headless input, output and confirm; a wiring test with fake models
from `bh_02.testing` for refusal, allowance, sub-agents and exit status; a real launch of the
installed script with pipes for R1, R10 and R11.

## How each constraint in the intent is met

| Constraint | Met by |
|---|---|
| The jail and approval rule hold in a headless run. | R4, R5, R7: the runner and `runner:approval` are unchanged, and only the answer to a question differs. |
| The credential rule in CLAUDE.md holds in a headless run. | The models row is unchanged, so the key takes the same path. R10's new output prints no config or environment. |
| No benchmark is built or run under this intent: benchmarks against Claude Code wait. | The design adds no benchmark code or run. |

## Open questions from intent

### Q1: What happens to a call that would need approval when the person allowed nothing?
- answer: answered

It is refused, the model is told, the run goes on and the refusal is reported (R4, R8, R9). This
comes from the intent's constraint that the approval rule holds, and from the jail and approval
page: with nobody to ask, the answer is no.

### Q2: What can the person's flag allow, and how finely?
- answer: carried

Carried to C1. The requirements take the recommendation: one flag, everything or nothing.

### Q3: How is the task given, and what does "what happened" look like?
- answer: carried

Carried to C2. The requirements take the recommendation: argument or standard input, the answer on
standard output, the rest on standard error, no machine-readable form.

### Q4: What does the exit status say?
- answer: carried

Carried to C3. The requirements take the recommendation.

### Q5: Is a headless run a session like any other?
- answer: carried

Carried to C4. The requirements take the recommendation: yes.

### Q6: What does a headless run do on a Mac, where the confined runner refuses to start?
- answer: answered

The same as the app (R14). From the code, the confined runner refuses to start on darwin and names
`--no-jail`; with `--no-jail` every input is asked about, so by Q1 it is refused without the flag.
A useful run there needs both flags.

### Q7: When is a run over if the model has answered while something it started is still running, and is a run bounded?
- answer: carried

Carried to C5. The requirements take the recommendation: wait for sub-agents, no new limit.

## Areas of concern

### C1: One flag may allow more than a run needs
- owner: Bruk Habtu

`--allow-all` covers inputs, extension loads, host tools and over-budget sub-agents together. On a
Mac, where a useful run needs `--no-jail` too, the model's code then runs unjailed with nothing
asked and nobody watching. Recommendation: one flag for the first version, and per-kind allowances
when a use appears.

### C2: Plain text may not be enough for a script
- owner: Bruk Habtu

A caller can't parse refusals or cost from standard error reliably. Recommendation: argument or
standard input in, plain text out; a JSON form waits for a use. The session's files hold the rest.

### C3: Exit status zero can follow a run that did less than asked
- owner: Bruk Habtu

With every call refused, a model can still answer, and the status is zero. A script that reads only
the status will not notice. Recommendation: keep zero for "the model answered" and report refusals
(R9).

### C4: Headless sessions fill the session list
- owner: Bruk Habtu

A script that runs many tasks in a directory buries the person's own sessions, and `--resume` with
no id picks a headless one. Recommendation: save them like any other for now.

### C5: An unattended run has no bound
- owner: Bruk Habtu

The main loop has no step or time limit, sub-agents are bounded in steps and not time, and with
`--allow-all` nothing stops a run that goes on spending. Recommendation: no new limit in this
intent; DRAFT-0006 decides bounds, and a caller can use `timeout`, which sends SIGTERM.

### C6: The model is told a person sees each input
- owner: Bruk Habtu

Unjailed, the python tool's section of the prompt says each input is put to the person. In a
headless run no person sees it. R8 corrects this only after a refusal, and with `--allow-all` not
at all. Recommendation: leave the prompt in this intent, since what a conversation began with is
kept and a resume in the app would have to change it back.

### C7: Extensions may not be loaded when the task is sent
- owner: Bruk Habtu

In the app, extensions load while the person types. A headless run sends the task at once, and the
loop waits only for the tools it requires (`python`), so an extension's tools may be missing from
the first request. Recommendation: accept this in the first version and have the plan check it; if
they are usually missing, wait for the extensions' first load before the task.
