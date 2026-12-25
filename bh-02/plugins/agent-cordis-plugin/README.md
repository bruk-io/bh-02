# agent-cordis-plugin

A harness-owned agent loop, the transcript it reads, `tools`, the tools it offers the model,
`system`, the system prompt it sends, `asides`, what it tells the model beside a call's result,
`access`, what is asked before a file is read or written, `executor`, where it reads the prompt
and asks `asides`, and `/compact`, which begins a new conversation from the model's summary.

| Row | Binds | Consumes |
|---|---|---|
| `agent:loop` | `loop`; config: `max_nudges` (default 2), `max_steps` (model steps a reply takes before the person is asked whether it goes on; 50, 0 for no limit), `requires` (the tools a conversation can't begin without; the shipped layer: `["python"]`), `wait` (how long it waits for them, and for a tool restarting; 30 s) | `model` (`complete`, `tool_changes`, `settings`), `tools` (`specs`, `get`, `ready`, `serve`), `transcript` (`messages`, `append`; `flush`, if it has one), `system` (`text`), `approval` (`unasked`), `output` (`confirm`), `asides` (iterated), `executor` (`run`) |
| `agent:tools` | `tools`: a `ToolBroker`, the tools rows register with `register(spec, run, *, runs, show, seconds, end)`, offered in name order | |
| `agent:transcript` | `transcript`; config: `path` (a JSON-lines file, made 0600 and written off the event loop), in memory when unset | |
| `agent:system` | `system`: the system prompt (`text()`: who the model is, the working directory and branch (its `.git/HEAD`, read from the root through no link), then the sections rows add, sorted by name); a broker, `add(name, section)`; config: `root` (default `.`) | |
| `agent:asides` | `asides`: a `Hooks` (cordis-helpers) of functions rows add with `add(fn)` | |
| `agent:carried` | `carried`: a `Hooks` of `() -> str` functions rows add with `add(fn)`, each one line of what the row keeps across `/compact` (the python row's: its namespace's names) | |
| `agent:access` | `access`: an `Access`, the functions rows add with `before_read(fn)` and `before_write(fn)`, which a tool asks before it opens a file (`refusal(kind, path)`) | |
| `agent:executor` | `executor`: a `OneAtATime`, which runs a call off the event loop once the one before it has ended | |
| `agent:conversation` | registers `/clear` and `/compact [WHAT TO KEEP]`, each restart queued in `jobs`; config: `timeout` (seconds, 300: /compact's summary), `loop` and `transcript` (the rows /compact restarts), `clear` (the rows /clear restarts: `loop`, `transcript`, `python`) | `model` (`complete`), `tools` (`specs`), `carried` (iterates), `loader` (`status`, `rows`, `restart`), `commands` (`register`), `output` (`show`), `jobs` (`put`) |

A reply answers one message: a model step, the calls it asked for, and again, until a
step asks for none. The model is
offered the tools rows register with `tools` (`agent:tools`, a broker; CodeAct's `python(code)`
is the python row's registration, and the loop knows of no tool by name), through the
provider's standard tool calling. The loop reads the list at a conversation's first request
(`tools.specs()`, in name order, so a row registering again after a restart changes nothing),
after the tools its config `requires` have registered: a message typed while one has not (right
after `/clear`, which restarts the python row with the loop) shows a `note` that it waits, `wait`
seconds at most, and one that never registers fails the message (`Unstarted`, `kind`
`tools_missing`, the message kept and answered `FAILED`). It keeps that list in the transcript
as a `tools` entry, since the list is the start of what a model server caches (`toolset.py`).
Before each message the model reads it reads the list again; a tool added, removed or redefined
since is kept as another `tools` entry (`changed`) and told on that message, as a changed prompt
is (`told`: each tool by name, the start of its description and its input's names), and the
person sees `told the model its tools changed since the conversation began`. A tool the
conversation has that is missing for less than `wait` seconds is taken for restarting, not
removed. What each request offers is the model's to choose (`tool_changes`): `fixed`, the
default and both shipped providers', offers the list the conversation began with for its life
(an added tool comes with the next conversation, `/clear` or `/compact`, and a call naming it
now says so; a call to a removed one answers that it was removed); `listed` offers the list as
the transcript last recorded it. A resumed session reads the lists from its transcript, so it
sends the same requests. Each call runs through the tool its
name has now (`called`: a tool that raises, or answers with something other than `{"content":
str, ...}`, answers with an error the model reads), one restarting waited for `wait` seconds,
and only once it may (`Asked`): at once when the `approval` rule says it runs unasked
(`approval.unasked({"name", "input", "runs", "title", "lines", ...})`, `shown`: the tool's own
`show(input)`, else its input as JSON; it runs in a runner that confines it, or is the memory
tool, `runs="memory"`, which is never asked), else on the
person's yes, which the loop asks itself (`output.confirm`, the approval modal). What approval
makes of a call is an `Answer` (`Asked.approve`): `unasked`, `yes` or `no`, which the loop
matches and never tests for truth (a `no` is a non-empty string). The name is looked up again after
the yes, since a tool's row may leave while the person is asked: a tool registered since runs the
call only if it would have been put to them in the same words, and otherwise the call is answered
with why it did not run. A no is its
answer (`DECLINED`: `denied: ...`), so approval is one rule for any model provider and any tool,
and the loop
keeps no copy of it. A call to a name it did not offer (`refusal`), or one whose input doesn't
fit the spec (`malformed`: a `required` property missing, one not of its schema's simple type),
is answered with text saying so, runs nothing, and is put to nobody. A reply stopped part-way
still answers every call: the one with its tool when the stop came with `interrupted: ... it may
have partly run`, one that had its result (the stop came while its asides were made or the prompt
read) with that result, the rest (the one at the approval question included) with `not run:
...`. A process that dies mid-call answers none (a step's entry is appended before its calls
run), so the next reply begins by answering each call of the last step that no `tool` entry follows
(`_unanswered_calls`) with `interrupted: bh-02 stopped before this call finished; it may have partly
run`, in the calls' order and before any request, with a call record of the time alone: so a
resumed conversation is whole and no provider is sent a call with no result after it. A call a tool's own call makes (an input's
`tools.NAME(...)`) runs the same way: the loop row serves it through the `tools` broker (`tools.serve(loop.nested)`, `tools.call`), so it is put
to the rule and the person as the model's own would be, run through the tool its name has now,
and given to `asides`, whose asides go with the result of the call that made it (`_nested`, one
list of the calls it made, each with its record and its asides); it
answers `{"content", "failed"}`, `failed` when it did not run (no such tool, its input malformed,
a no) or the tool failed. The transcript and the tools are rows of their own, so the conversation and
the namespace outlive the loop: replace `model` (or the ui) and the loop reloads while it
carries on.

The loop asks `asides` about the person's message too, with an empty `name`, `input`, `result`
and `touched`, and puts what they say on that message: how a background sub-agent that ended
reaches an idle parent.

After each call that ran, the loop calls every function in `asides` with
`{"name", "input", "result", "touched"}` (`touched`: the files the call opened, as its tool
answered; the python tool's are its Python process's `touched()`) and puts what they return
after the result as asides (`asides_for`, sorted, so the order rows added them in means nothing;
one that fails says so in one line). The `tool` entry keeps them as a list too (`asides`, `[]`
for none and for a call that never ran), beside the text the model reads (the result, then each
aside, then any change in the instructions, each after a blank line), so what was told is read
back whole, never searched for in a text the result and the other asides share. The person sees
the call's own result, and a `note` for each of those asides, by its first line. `asides` is a
row of its own, depending on nothing, so neither the loop nor a row adding to it reloads the
other; a row that adds to it (`memory:on_touch`) depends on `transcript`, so `/clear` starts it
afresh and it tells a new conversation again; it reads its `messages` too, so a resumed one is
not told again an aside a `tool` entry's `asides` hold (CONTRACTS.md: transcript).

**Limits.** A reply takes `max_steps` model steps (50; a fed-back one counts, and 0 is no limit).
Before the next one the loop puts a limit question to `output.confirm` itself, never to
`approval`: `{"name": "limit", ...}`, with no `runs`. A yes gives `max_steps` more; a no, or no
`output`, ends the reply with an assistant entry that says so, a `note`, and a `stop` with reason
`limit`, and the next message is answered as usual. A tool registered with `seconds` (the python
tool, 600) has each call run in a task under an allowance (`cordis_helpers.Allowance`); when it is
spent the question is put beside the running call, which takes it down if it ends first. A yes
renews; a no calls the tool's `end()` and adds to the result that it reached its time limit and
that the work should be split. A stopped reply cancels the call and the question and waits for
both. No question the loop puts counts against a time limit, and before each model step and each
call the loop waits while an allowance it runs under is held (`cordis_helpers.clear`), as a
background sub-agent's is while the person is asked about it.

Each model step is classified by `stops.classify` (pure; the table is in its docstring): only
`act` runs calls, only `answered` ends the reply, and a
truncated, silent or undecodable step is fed back with harness's own wording up to
`max_nudges` times per reply. A step that did not act keeps no calls on its transcript
entry, so nothing is left for a result to answer. A reply the person stops while a step streams
(Ctrl-C closes it) still answers its message in the transcript: what the step said so far, then
`[the person stopped this reply here]` (`STOPPED`), so the next request does not ask the stopped
message again; a model step that raises (a 429, a dropped connection) is answered the same way,
with `[this reply failed here; the person saw the error]` (`FAILED`). A provider's assistant
message rides on its
entry as `provider`, for the model to replay unchanged.

Every request begins with the system prompt the conversation began with (`system.text()`, the
python tool's section among the rest), kept in the transcript as its first `{"role": "system"}` entry
([why](../../../docs/bh-02/how-it-works/prompt-and-asides.md#why-the-prompt-stays-fixed-for-a-conversation)). The loop still reads
the prompt before each message the model reads (the person's message, an input's result, a
nudge); when it reads differently from what the model was last told, what changed
(`prompt.changes`, pure: each part, a paragraph, that is new or reads differently, whole, and
the first line of each that is gone) goes with that message as an aside, while the person sees a
`note`.

The new reading is kept as another `system` entry, but not whole: as the edits that turn the
last reading into it (`prompt.edits`, pure: for each run of paragraphs that reads differently,
where it starts, how many are gone and what stands there now, `{"at", "drop", "add"}`), so a
session where extensions load, the branch switches or CLAUDE.md is edited keeps the prompt in its
transcript once, not once per change. What the model was last told is the first entry with
each later one's edits applied in turn (`prompt.latest`, pure), which the loop works out when it
meets a transcript it has not read and then keeps up itself. An entry whose edits `edits`
could not have made (a transcript edited by hand or damaged) is passed over, the reading before
it standing, so the session still answers and its next change is kept as edits from that one. Only the first entry reaches a
model, as `{"role": "system", "content"}`; the edits are the loop's own. A loop that reloads (a
new model, a new ui), or one over a resumed session, carries on from what the transcript says
the model was told; `/clear` empties it, so the next conversation begins with the prompt as it
reads then.

The date is not in the prompt, which would then read differently every midnight. The loop tells it with the person's message instead (`reply`), when the transcript has told no
date yet or the last one it told is another day's: the entry's content starts
`(Today's date: 2026-10-07.)` and the entry carries the date as `"today"`, which is how the loop
finds the last one told. So a resumed session (the transcript is a file) does not tell it again
the same day, and `/clear` (an empty transcript) does. A message that also tells a change in the
instructions has the date first, then the change, then the person's words. The date is the day
where bh-02 runs, taken from the loop's clock (below). The providers send `content` alone, so
`today` never reaches a model.

The loop reads time from one clock value, `LoopModel`'s `clock` (`records.Clock`: `now()`, an aware
UTC time, and `monotonic()`, seconds for durations; the real one in the `agent:loop` row, a test
gives its own: `agent_cordis_plugin.testing`). It records on the entries it appends, besides the
conversation (decision-0009; CONTRACTS.md: message, step record): on a person's message (a feedback
line and an unanswered message too) `at`, when it came; and on each assistant entry a model step made
(a `STOPPED` or `FAILED` one too) `step`: `at` (when its request was handed to the model),
`first_chunk` and `took` (seconds to its first and last chunk of any kind), `model` (the id the
provider's `usage` chunk named), `usage` (the step's usage chunks summed, `cost_usd` included, by
`records.summed`, which `/compact` sums its own with), `settings` (the model's optional `settings`
attribute, only on a conversation's first step and when it differs from the last one recorded, found
from the end of the transcript, so a resumed conversation compares with what it recorded) and
`tool_changes` (only when `listed`). A field is left out only where there is nothing to record (a step
that got no chunk has no `first_chunk`), and no provider sends one (`replayed` and `records_for` read
the keys they use). The
entry that answers a message the model was never asked (the reply stopped while the prompt was read)
is no step and has no `step`.

It records on each `tool` entry the call it answers, `call` (CONTRACTS.md: call record): `at` (when
the call reached approval, or was refused before it), `answer` (the `Answer`, written as its
word), `waited` (seconds from the question put to the person to their answer, a wait queued behind
another question included, and only when they were asked: the `unasked` ones have none), `took`
(seconds its tool ran, a question the tool puts during its run inside it), `child` (the sub-agent
the call started: the `agent` tool's result names it beside `content`, and `called` keeps it as it
keeps `touched`) and `nested` (the calls its input made through `tools`, each a record of its own with
its tool's `name`, in the order they ended, a refused or declined one included). A call refused
before approval, or never reached because the stop came first (`not run: ...`, the one at the
approval question included), has `at` alone, as does one a crash left unanswered and the next
reply answered (its `at` is when that reply began); one the stop interrupted has what it had by
then, its `took` up to the stop. A `_Call` collects a call's record as `_Step` does a step's.

Reading the prompt (`system.text()`, whose sections may read many files: memory's reads every
CLAUDE.md, the python tool's asks its jail what it reads) and asking `asides` (memory's on-touch function reads rule
files) run on `executor` (`executor.OneAtATime`, in a thread), not on the event loop, which
cordis and the TUI share, so a slow section function never freezes the app. The transcript is
changed only once each is done, so a reply stopped meanwhile leaves it whole (stopped while the
person's message was being dated and the prompt read, the message is kept and answered as
stopped, as one stopped in its first model step is). What runs there must not need the event
loop: a section function and an `asides` function each read and return text.

One runs at a time, and nothing stops one part-way: a stop ends the reply's wait (but for the
`asides` call, which a stop waits for, so its asides are told), and the reading finishes in its
thread, unused: what it returned or raised goes nowhere, logged by no one. `executor` keeps the
call in flight, and the next waits for it before it begins, so stopping reply after reply while
a slow prompt is read leaves one reading running, not one per stop. `executor` is a row of its
own (`agent:executor`) that depends on nothing, like `asides`: `/model` and `/clear` reload the
loop, a new `LoopModel`, but not `system`, whose caches take no lock, nor `executor`, so the new
loop's first reading waits for the one the last loop left running too, and `system`'s sections'
caches are used by one thread at a time. Only a new `executor` (its row restarted, or replaced
by a layer) knows nothing of a call the last one left running, and may start one beside it. A
`LoopModel` built without one (a test, direct use) makes its own. Each call's thread is a daemon's, not the
default executor's (`asyncio.to_thread`'s): `asyncio.run` joins those as bh-02 ends, and the
interpreter at exit, so a reading left running would hold bh-02 open until it finished; a
daemon's is left to the end of the process, and its answer to an event loop that has closed
goes nowhere.

The transcript's file is written off the event loop too. `FileTranscript.append` stays
synchronous: it commits the entry in memory and queues its line to `host_paths.Appender`, which
writes it on a thread of its own, in order, to a file made at 0600 through no link. The file is
therefore a few entries behind the memory for a moment, and the loop flushes it (`flush()`, an
optional method of a transcript that writes behind the loop; `MemoryTranscript` has none and is
asked for none) at the end of every reply, however it ends: answered, failed, stopped, or closed
by the ui. A command runs only after the reply before it has ended (the chat row reads its next
line then, and only once `jobs.settled()`), so `/clear` and `/compact` read and replace a file
with no write pending, and a reply that ends has left every entry of it in the file. A line that
can't be written (a full disk) is not dropped: the next `append` and the flush raise it, and
nothing after it is written, since a file with a hole in it would resume as another conversation.
It is raised as `TranscriptWriteFailed`: an `OSError` with a `kind` (`transcript_write_failed`) and
a `message`, so it is a recoverable failure (CONTRACTS.md: errors) and `chat:converse` shows it
and carries on, where the writer's bare `OSError` ended bh-02 with a traceback and the
conversation in memory lost. The message names the file, the error of the write, and what to do:
free some space if the disk is full (or put right what the error says), then `/restart
transcript`, which carries on from what the file holds; the entry that failed and the ones after
it are not in it. Until then every `append`, `check`, `flush` and the row's leaving raise it, so
the next message is refused before the model is asked. The row's leaving raises it too, and the
restart goes on all the same.
The transcript row enters its file, so a restart (or a retired sub-agent) writes what is queued
and closes it.

A file replaced under a transcript is refused, not written to. `/clear` and `/compact` replace the
transcript row's file by rename and queue the restart of the loop and the transcript; if that
restart fails (the person is told), the transcript still mounted is the old conversation's, its
descriptor on the old file's inode (or, if it had written nothing yet, about to open the new
file after the old conversation). The appender checks before every write that the file at the
path is the one it means (`host_paths.Replaced`), and `FileTranscript` says a refusal as
`TranscriptReplaced`: an `OSError` with a `kind` (`transcript_replaced`) and a `message`, so it is
a recoverable failure (CONTRACTS.md: errors) and `chat:converse` shows it and carries on. The
message names `/restart transcript`, which begins the conversation the file holds; until then
every `append`, `flush` and the row's leaving raise it, nothing is written to the old file (the
`.bak`) or the new one, and an entry refused by `append` is not kept in memory. The appender's check
is on its writing thread and made before a write, and nothing is queued between the rename and the
first message after a failed restart, so the loop has the transcript look at its file first
(`check()`, an optional capability of `FileTranscript` like `flush()`; `MemoryTranscript` has none),
awaited at the start of a reply before it appends anything: the reply is refused before the model is
asked and keeps nothing. The look is the one stat the thread makes, queued behind no write at that
point (the reply before flushed) and awaited with the event loop free, so the event loop makes no
stat and waits on no disk; it is no flush, so a reply still flushes once, at its end.

A transcript file read when the row starts (a resume, or `/compact` reading it) may end in a
write that was cut short: a process killed mid-write leaves a last line with no newline that is
not JSON. That is an entry that was never made, so the file is mended before the appender's first
write: the unfinished line is kept beside the file (`transcript.jsonl.torn`, and
`transcript.jsonl.torn.2`, ... the first name not taken, as `.bak` is: an earlier one is never
replaced or read, and each is made at 0600 through `host_paths.write_beneath`, no link followed),
then the file is cut to its last whole line, so the next entry starts a line of its own instead of
being glued onto the bytes. The bytes are kept before they are cut: when they can't be (a link at
the name, no room), the transcript stops with that reason and the file is as it was. A last
line that is whole but for its newline (cut at the final byte) is an entry: it is read and given
its newline. Only that last line is forgiven. A line that is not JSON anywhere else, or a last
line that ends in a newline, is damage and not a write cut short: the row stops, with a
`ValueError` naming the file and the line number and telling the person to repair or remove the
line, or begin a new session without `--resume`, and nothing is changed. Nothing tells the person
a torn line was set aside; the `.torn` file is where to look when the last reply seems missing.

`/compact` (`agent:conversation`, `conversation.py`) is for a conversation grown long: a local model
processes more prompt before each first token, and any model nears its context window. It asks
the model for a summary in one step: the request is the loop's own (`loop.request_for`: the
prompt the conversation began with, then the conversation) with the registered tools offered
as with every step (`tools.specs()`), so a model server reuses its work on the conversation, then bh-02's message
asking for the summary in plain text, for the model itself to carry on from, naming what its
Python namespace holds (`asked`; `/compact WHAT TO KEEP` adds what the person wants kept). What the
namespace holds comes from the Python process, not the model's memory: `/compact` calls each
function in `carried` (in a thread, as it runs; one that raises, or gives no text, is left out and
`/compact` goes on), and the lines go last in the request (`the python REPL holds: hits (list, 42
items), ...`), where the request says the names are listed below it. Nothing carried (no Python
process, or an empty namespace) leaves the request as it was. A call
a crash left unanswered, in a session resumed and compacted before its next message (the loop
answers it at its next reply, which `/compact` does not go through), is answered in that request
as the loop would answer it (`loop.lost_answers`: `interrupted: bh-02 stopped before this call
finished; it may have partly run`, a call record of the time alone, its `at` the time of the
request), so the model is never sent a call with no result after it; the file's entries are not
changed, and the new conversation does not hold the answers. A call the step makes is never run,
and a step that calls, is cut off, says nothing or refuses gives no summary (`stops.classify`):
the answer says why (and what the step cost, as one `usage` event, which still counts) and
nothing changes. A conversation that is only the last
summary, nothing said since, is not compacted again. A command runs in the chat row's task and
Ctrl-C stops only a reply, so the step has `timeout` seconds, and a note says so as it begins
(the row shows it itself, `output.show`, since the chat row shows a command's answer only once
it has one); past them it is closed (its provider stops) and nothing changes. The person
leaving cancels the command (`chat:converse` races it against `input.closed()`): the step is
closed and nothing has been written. The summary then begins the new conversation (`seeded`:
bh-02's message that the conversation carries on from an earlier one, as the person's,
then the summary as the model's answer, so the roles alternate; the message stays at the
conversation's start, a resume's too, so it says the namespace was kept at the compaction and
empties as the python tool's instructions say; with lines carried, it ends with them as what was
held when the conversation was compacted, "and not necessarily now", since a resumed session's REPL
is empty). The system prompt does not change, and nothing is told with an input. The seed also records the step (decision-0009,
Conversations): the message carries `at` and `seed: {keep}`, the text the person gave `/compact
WHAT TO KEEP` (`""` for none), so no reader matches the seed's wording (`/compact` itself knows a
seed by the field alone), and the summary carries the
step's record (`at`, `first_chunk`, `took`, `model`, `usage`, `settings`). The step is collected
by the loop's own `Step` over the loop's own `Clock` (`summarise`), so one piece of code builds
both records, with the model's `settings` and `tool_changes` read as the loop reads them; the summary is
its conversation's first step, so its `settings` are always recorded and the loop's first step after
it records them again only if the model changed. The seed is written over the transcript row's file in one step
(`transcript.rewrite`: written whole beside it, then renamed over it, the old file kept under
the first of `.bak`, `.bak.2`, ... not taken, so no compaction's backup replaces another's; the new
file and the backup are made at 0600, not the umask's),
and the loop and the transcript restart, together. The new conversation holds no `system`
entry and no date, so the loop reads the prompt afresh for its first message (folding in
whatever changed since the old one began, with no aside of a change) and tells the date. The
python row is not restarted: the summary names what its Python process's namespace holds. The answer is `cleared`
(`compacted`: what `commands` holds for the model's next message, `!`'s output, is kept, since
the summary was written from what the model read, which never held it), a note carrying the
summary, the step's usage as one event (counted in the session's totals), then `restarting`
the two rows, so the ui drops the old conversation and a resume's replay starts at the summary.
The restart is queued before the chat row shows the answer, and stops the chat row: the note
comes second whatever the provider sent, as `/clear`'s does, so it is shown before then.

`/clear` (the same row) is that rewrite with an empty conversation: written over the
transcript row's file in one step, the old kept as `.bak` (`.bak.2`, ...), so a cleared
conversation is never lost, and the rows in `clear` restart together (the loop, the transcript
and the python row, so the namespace empties with the conversation). A transcript with nothing in
it yet, one kept in memory, or a row another component fills is not written: its restart is the
new conversation. The answer is `cleared` (not `compacted`, so what `commands` holds for the
model is dropped), a note saying so and where the old conversation is kept, then
`restarting`.

The conversation row depends on `model`, `tools` (only its `specs`), the loader, `commands`,
`output` and `jobs`, and on neither `loop` nor `transcript`: a restart of them reloads what depends on them,
which would cancel the row's own work half-way. It finds the conversation's file from the
transcript row as the loader mounted it (`loader.rows`: a running `agent:transcript` row's
`path`, whatever the layer files say now), so it needs a session's transcript (one kept in
memory, or a row another component fills, can't begin again from a summary, and /compact says
so). Both commands' restarts are queued in `jobs` (CONTRACTS.md: jobs), never run in the chat
row's task, which they reload; the chat row reads its next line once they are done. A restart
that fails is told to the person (the jobs row's `output.notice`), since the new conversation
is written by then. Both are one row's, beside the transcript they rewrite, rather than the operator's:
the operator keeps not depending on the model, and nothing outside the row has to be kept in
step with the transcript row's file.
