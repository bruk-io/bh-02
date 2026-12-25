"""The chat row. It is the loop as work its component owns, so it stops when its input or
output leaves and starts again against the replacement. It also provides that work's own task as `done`
(CONTRACTS.md), which is how the shell's bootstrap knows the chat row itself has finished, and
gets the error that ended it: cordis owns no task a component starts, so it reports neither."""

import asyncio
from collections.abc import Iterator

from bh_02_keys import COMMANDS, DONE, INPUT, JOBS, LOOP, OUTPUT
from chat_cordis_plugin import chat
from cordis import Context, Inverse, component
from cordis_helpers import require, while_up

__all__ = ["converse"]


@component(inject=(LOOP, INPUT, OUTPUT, COMMANDS, JOBS), provide=(DONE,))
def converse(ctx: Context, config: object) -> Iterator[Inverse]:
    """An interactive chat: `use = "chat:converse"`. A line `commands` claims (a `/command`, or
    `!` and a shell command) goes to it; what `commands` holds for the model (`!`'s output) goes
    with the next message, and survives this row's restart, since `commands` holds it. It reads
    a line only once no restart a command queued in `jobs` is pending."""
    loop: chat.Loop = require(ctx[LOOP], chat.Loop, "chat: loop")
    input: chat.Input = require(ctx[INPUT], chat.Input, "chat: input")
    output: chat.Output = require(ctx[OUTPUT], chat.Output, "chat: output")
    commands: chat.Commands = require(ctx[COMMANDS], chat.Commands, "chat: commands")
    jobs: chat.Jobs = require(ctx[JOBS], chat.Jobs, "chat: jobs")
    task = asyncio.create_task(chat.converse(loop, input, output, commands, jobs))
    yield while_up(task, lambda error: None)  # whoever awaits `done` gets the error
    ctx.set(DONE, task)
