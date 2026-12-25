"""The rows: the commands broker under `commands`; `jobs`, where commands queue the restarts
they ask for; the operator's commands registered into the broker; and `!`, a shell command,
the prefix claimed in it."""

import functools
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Protocol, runtime_checkable

from bh_02_keys import COMMANDS, HOST, JOBS, LOADER, OUTPUT
from commands_cordis_plugin.jobs import Jobs
from commands_cordis_plugin.operations import Loader, Operator, Queue
from commands_cordis_plugin.registry import Commands, CommandSpec, Run
from commands_cordis_plugin.shell_command import KeyNames, ShellCommandConfig, run_line
from cordis import Context, Inverse, component
from cordis_helpers import configured, lost, perform, require, while_up

__all__ = ["jobs", "operator", "registry", "shell_command"]


@runtime_checkable
class _Registrar(Protocol):
    """What a row that offers commands needs of the `commands` value."""

    def register(self, spec: CommandSpec, run: Run) -> Callable[[], None]: ...


@runtime_checkable
class _Claimant(Protocol):
    """What a row that takes the lines starting with a prefix needs of the `commands` value."""

    def claim(self, prefix: str, spec: CommandSpec, run: Run) -> Callable[[], None]: ...


@runtime_checkable
class _Notices(Protocol):
    """What the jobs row needs of the `output` value: a line told to the person."""

    async def notice(self, message: str) -> None: ...


@component(inject=(OUTPUT,), provide=(JOBS,))
def jobs(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `jobs` row: `use = "commands:jobs"`. The restarts commands queue (`put`), run one
    at a time in this row's own work, a failure told to the person (`output.notice`); and
    whether any is pending (`settled`), which the chat row waits on before it reads a line. It
    depends on `output` alone, which never reloads, so only a restart that names it or `output`
    reloads it, and that one still runs to its end: the loader's `restart` is not stopped by its
    caller being cancelled."""
    output = require(ctx[OUTPUT], _Notices, "jobs: output")
    value = Jobs(output.notice)
    # a job's own failure is told by `perform`; `lost` records the loop's own, should it die
    yield while_up(perform(value.queue, output.notice), lost(ctx))
    ctx.set(JOBS, value)


@component(provide=(COMMANDS,))
def registry(ctx: Context, config: object) -> None:
    """Fills a `commands` row: `use = "commands:registry"`. Rows register commands into it, and
    rows in a layer claim line prefixes."""
    ctx.set(COMMANDS, Commands())


@runtime_checkable
class _Keyed(Protocol):
    """What the shell-command row needs of the `host` value: `key_envs`, each variable an
    endpoint of a models file reads as its key, as the files are now (CONTRACTS.md: host)."""

    @property
    def key_envs(self) -> Mapping[str, Sequence[str]]: ...


@component(inject=(COMMANDS, HOST))
def shell_command(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `shell-command` row: `use = "commands:shell_command"`. A line starting with `!`
    (`prefix`) runs as a shell command, as the person, in the project (`cwd`), its output
    captured and stopped at its `timeout`; what it printed is shown, and the model reads it with
    the person's next message, so the command's environment lacks the variables the models files'
    keys read (`host.key_envs`, read again for each command; one once named stays out, since it is
    still in bh-02's environment), as it lacks `ANTHROPIC_*` and `CLAUDE*`. It claims the prefix in
    `commands`, which only a layer's row can: an extension reaches `commands` through its
    `register` alone."""
    settings = configured(config, ShellCommandConfig, "shell-command")
    commands = require(ctx[COMMANDS], _Claimant, "shell-command: commands")
    host = require(ctx[HOST], _Keyed, "shell-command: host")
    spec: CommandSpec = {
        "name": "shell",
        "help": "run COMMAND in your shell, here, as you; the model reads its output with your next message",
        "usage": "COMMAND",
    }
    keys = KeyNames(lambda: host.key_envs)
    run = functools.partial(run_line, config=settings, withheld=keys)
    yield commands.claim(settings.prefix, spec, run)


@component(inject=(COMMANDS, LOADER, JOBS))
def operator(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills an `operator` row: `use = "commands:operator"`. /rows, /explain and /restart, over
    the loader that mounted it. A restart is queued in `jobs`, run after the command has
    answered, and one that fails is told to the person there. It depends on neither `model` nor
    `models`, so a composition without them keeps these commands, and a switch never reloads
    it."""
    commands = require(ctx[COMMANDS], _Registrar, "operator: commands")
    loader: Loader = require(ctx[LOADER], Loader, "operator: loader")
    queue: Queue = require(ctx[JOBS], Queue, "operator: jobs")
    for spec, run in Operator(loader, queue).specs:
        yield commands.register(spec, run)
