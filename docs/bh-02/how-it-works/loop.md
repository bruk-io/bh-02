# The loop

The agent loop is bh-02's own row, `agent:loop`. It sends the conversation to the model, runs the
tool calls the model asks for, and decides when a reply is done. Every model goes through the same
loop: only the model row's provider differs.

## A reply

A reply answers one message. It takes one model step or more:

1. The loop sends the model the conversation: the system prompt, then the transcript. It offers
   the tools rows have registered with `tools` (`agent:tools`, a broker), through the provider's
   standard tool calling. In the shipped composition that is one tool, `python`.
2. The model answers, or asks for calls to its tools.
3. The loop asks the `approval` rule whether each call may run unasked (and you, when it says
   no), runs it through the tool its name has (a `python` call is an **input** to the Python
   process), and adds the tool's answer to the transcript as the call's result, with any asides
   rows add ([The prompt and asides](prompt-and-asides.md)).
4. Back to 1, until the model answers without asking for a call.

A call to a tool the loop did not offer, or one whose input doesn't fit the tool's spec (a
`python` call without `code`), is answered with text saying so, and nothing runs. A call you
turn down is answered with that.

## The tools

The loop reads the list of tools at a conversation's first request, after the ones its
`requires` names have registered (the shipped layer requires `python`; a message typed right
after `/clear`, when the Python process is starting again, says it waits), and keeps it in the
transcript. It offers that same list, in name order, for the rest of the conversation, since the
list is the start of what a model server caches
([why](prompt-and-asides.md#why-the-prompt-stays-fixed-for-a-conversation)).

When the tools change partway through (an extension registers one, a layer edit adds a row),
the loop keeps the change in the transcript and tells the model on the next message it reads,
the way it tells a changed system prompt, and you see "told the model its tools changed since
the conversation began". The list offered stays as it was: an added tool is offered from the
next conversation (`/clear` or `/compact`), and a call to a removed one doesn't run. A resumed
session sends the same requests it would have. A tool's row tells the model about its tool in a
section of the system prompt, never in the tool's description.

The transcript is a row of its own (`agent:transcript`), written to the session's
`transcript.jsonl`. So a `/model` switch, which reloads the loop, keeps the conversation.

The file is written on a thread, in order, so the screen never waits on a disk, and the loop waits
for the last write when a reply ends, however it ends. `/clear` and `/compact` run only after the
reply before them, so they find every entry. The file, its backups and the session's directory are
readable by you alone (0600 and 0700, not the umask's). A line that can't be written (a full disk)
is an error at the end of that reply, not an entry quietly missing from the file: bh-02 tells you
which file, what failed and what to do (free some space, then `/restart transcript`, which carries
on from what the file holds), writes nothing more to it until then, and the chat carries on. If
`/clear` or `/compact` replaced the file and the restart that follows failed (you are told), the old
conversation is still running over a file that now holds the new one: bh-02 writes nothing more to
it, and the next message answers, before the model is asked, with an error that says
`/restart transcript` begins the new conversation.

## Steps that don't count

The loop classifies every step. Only a step that asks for calls runs them, and only a step that
answers ends the reply. A step that was cut off, said nothing, or asked for a call that can't be
read doesn't count: the loop tells the model why (a nudge) and asks again, up to `max_nudges` times
a reply (2 by default). So a cut-off step is never taken for the answer.

## Limits

A reply that goes on and on asks you before it does. After 50 model steps, and before the next,
the loop asks whether it keeps going; a yes gives 50 more, and a no ends the reply, which says it
stopped at its step limit. A `python` input still running after 600 seconds asks too, without
being stopped while you decide; a no interrupts it, keeps what it printed and tells the model to
split the work. A background sub-agent asks after 1800 seconds and starts nothing new until you
answer.

| Limit | Row and config | 0 |
|---|---|---|
| 50 model steps of a reply | `loop`, `max_steps` | no limit |
| 600 seconds of a `python` input | `python`, `seconds` | no limit |
| 1800 seconds of a background sub-agent | `agents`, `background_seconds` | no limit |

Only you can say yes: the approval rule and `--no-jail` do not answer a limit question, and with
nobody to answer the work ends. Time any question is open counts against none of the limits. A
`--patch` layer changes one; it replaces the row's whole `config`, so a `loop` override keeps
`requires = ["python"]`.

## Stopping a reply

`Ctrl+C` stops the reply, and the loop closes the model step: the `claude-code` provider
interrupts Claude Code, the `openai` provider closes its stream. Every call the model asked for is
still answered in the transcript: the one running as interrupted (it may have partly run), the
rest as not run. The stopped reply stays in the transcript with what it said and that it was
stopped, so your next message doesn't redo it. A step that fails (a 429, a dropped connection)
is kept the same way, with what it said and that it failed.

If bh-02 itself dies while a call runs (it is killed, or the machine loses power), nothing answers
the call, and the conversation you resume holds a call with no result. Your next message makes it
whole first: each such call is answered, before the model is asked anything, as interrupted by bh-02
stopping (it may have partly run). Otherwise the provider would reject the call with no result, or
the model would answer it by running the call again.

## The model row and its providers

The `model` row (`models:model`) is one model step per call. Two providers fill it:

- **`claude-code`**: Claude through Claude Code (the Claude Agent SDK), the route for a
  subscription token or a company gateway. Claude Code only carries steps: it runs none of its own
  tools, loads no settings (but a gateway's one layer of bh-02's) or `CLAUDE.md`, and doesn't
  compact. The `python` tool is declared to it through an
  in-process MCP server and never runs there: a call waits for the loop's next request to bring
  its result. One Claude Code process holds a conversation, and its state is kept in the session's
  `claude/` directory, so `--resume` continues it.
- **`openai`**: any OpenAI-compatible `/chat/completions` endpoint, one streamed request a step.

Because the loop, not the provider, runs the calls, approval is in one place for every model, and
nothing in the loop depends on which provider answers.

The agent plugin's README has the loop in full ([agent-cordis-plugin](../reference/plugins/agent.md)),
and the models plugin's README has both providers
([models-cordis-plugin](../reference/plugins/models.md)).
