"""The values a headless run binds in place of the app: `input`, `output` and `frame`
(CONTRACTS.md), with nobody at the keyboard.

`input` gives the run's task once, then ends the run when its sub-agents have: `None` if the
reply ended `answered`, else `Unanswered`. `output` writes the text of the step that answered to
standard output and everything else to standard error, keeps the history the app would have kept,
and answers every question with the run's own allowance, keeping what it refused to list at the
end. That answer is the one place the policy of a headless run is: the askers and the `approval`
rule are what they are in the app. `frame` shows nothing, and holds the roster of sub-agents.

The streams are the row's to give, so a test gives its own.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TextIO, runtime_checkable

from tui_cordis_plugin import render
from tui_cordis_plugin.history import History, merged

__all__ = [
    "HeadlessConfig",
    "HeadlessFrame",
    "HeadlessInput",
    "HeadlessOutput",
    "Roster",
    "Rostered",
    "Settles",
]

type Remover = Callable[[], None]
type Event = Mapping[str, Any]

# Why a no is a no here (`output.why_no`): the askers put it in what they tell the model.
_NOBODY = "this run has nobody to ask"


@dataclass(frozen=True, slots=True)
class HeadlessConfig:
    """The headless row's config, which `bh-02 run` puts over the `ui` row's: the `task`, what
    says whether every question is answered yes (`allow`), and the file the app would keep what
    it shows in (`history`).

    `allow` is a function and nothing else: no value a TOML file can hold is one, so no layer or
    `--patch` file turns the allowance on, even one naming this component in a row of its own."""

    task: str
    allow: Callable[[], bool]
    history: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.task, str):
            raise TypeError(f"the headless row's `task` is {self.task!r}; give it the text of the task")
        if not callable(self.allow):
            raise TypeError(
                f"the headless row's `allow` is {self.allow!r}, which no file can set: only "
                "`bh-02 run --allow-all` allows what would be asked about. Take `allow` out of the layer"
            )


class _Unanswered(Exception):
    """The run got no answer. Shaped as a recoverable failure (`kind`, `message`), so the chat
    row's `done` carries it to the command line, which says it in one line and exits non-zero."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.kind = "unanswered"
        self.message = message


@runtime_checkable
class Settles(Protocol):
    """What the headless row needs of the `loader` value: to wait until no row is coming up."""

    async def settle(self) -> None: ...


@runtime_checkable
class Roster(Protocol):
    """What the headless frame needs of the `roster` value (CONTRACTS.md: roster)."""

    def running(self) -> int: ...
    def watch(self, hear: Callable[[], None]) -> Remover: ...


@runtime_checkable
class Rostered(Protocol):
    """What the headless agents row needs of the headless row's `frame`: somewhere to hand the
    roster."""

    def hand(self, roster: Roster) -> Remover: ...


class _Lifecycle(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def fiber(self) -> str: ...
    @property
    def error(self) -> str | None: ...


def _step_text(so_far: str, event: Event) -> str:
    """The text of the step a reply is in, after `event`: it grows with the model's text and
    starts again where a step ends (a call, its result, a stop)."""
    match event.get("type"):
        case "text":
            return so_far + str(event.get("text", ""))
        case "tool_call" | "tool_result" | "stop":
            return ""
        case _:
            return so_far


def _final(text: str) -> str:
    """The answer as standard output gets it: ending in a newline, as a line of output does."""
    return text if text.endswith("\n") else f"{text}\n"


def _refused_line(question: Event) -> str:
    """One refused question as the list at the end names it: its title, and the sub-agent that
    asked, if one did."""
    title = " ".join(render.approval_title(question).split())
    if not render.asked_by_a_sub_agent(question):
        return title
    agent = question["agent"]
    return f"{title} (asked by agent {agent.get('name')} ({agent.get('type', '?')}))"


def _refusal_list(refused: Sequence[str]) -> str:
    """What standard error says of everything refused."""
    listed = "".join(f"\n- {line}" for line in refused)
    return f"refused, since {_NOBODY}:{listed}"


class HeadlessOutput:
    """Implements `output` with nobody there to see it.

    `out` gets the text of the step that answered and nothing else; `err` gets notes, the other
    stops, a line for each call, failures and the list of what was refused. `history`, when
    given, gets the entries the app records, each run of streamed text joined."""

    def __init__(
        self, allow: Callable[[], bool], out: TextIO, err: TextIO, history: History | None = None
    ) -> None:
        self._allow = allow
        self._out = out
        self._err = err
        self._history = history
        self._run: list[Event] = []  # entries of one type, not yet recorded: a run of streamed text
        self._refused: list[str] = []  # refused and not yet listed
        self.stopped: str | None = None  # why the last step that stopped did, by the loop's word

    async def show(self, events: AsyncIterator[Event]) -> None:
        """Take a reply's events (or a note's) as they come. Each call keeps the text of its own
        step, since a sub-agent's note is shown while the reply streams."""
        text = ""
        try:
            async for event in events:
                self._keep(event)
                match event.get("type"):
                    case "tool_call":
                        self._say(render.tool_call_head(event))
                    case "note":
                        self._say(str(event.get("text", "")))
                    case "stop":
                        self.stopped = str(event.get("reason", ""))
                        if self.stopped == "answered":
                            self._answer(text)
                        else:
                            self._say(render.stop_line(event))
                text = _step_text(text, event)
        finally:
            self._keep({"type": "reply_end"})
            self._record()

    def asked(self, task: str) -> None:
        """Keep the task in the history, as the app keeps what the person sent, after saying what
        the history could not do when it was read (a trim that failed)."""
        if self._history is not None and self._history.warning is not None:
            self._noted(self._history.warning, "failure")
        self._keep({"type": "user", "text": task})
        self._record()

    async def notice(self, message: str) -> None:
        """Say a failure the run can carry on past."""
        self._noted(f"error: {message}", "failure")

    async def confirm(self, question: Event) -> bool:
        """The run's allowance, whatever is asked. A no is kept for the list at the end."""
        if self._allow():
            return True
        self._refused.append(_refused_line(question))
        return False

    def why_no(self) -> str:
        """Nobody said no: there is nobody to ask."""
        return _NOBODY

    def report(self) -> None:
        """List what was refused and not yet listed; nothing when nothing was."""
        if not self._refused:
            return
        refused, self._refused = self._refused, []
        self._say(_refusal_list(refused))

    def lifecycle(self, event: _Lifecycle) -> None:
        """Say a row of the session's that failed; a sub-agent's rows are its own."""
        if render.of_a_sub_agent(event.fiber):
            return
        if (line := render.lifecycle_line(event.kind, event.fiber, event.error, False)) is not None:
            self._noted(line, "failure")

    def _noted(self, text: str, kind: str) -> None:
        """bh-02 speaking outside a reply."""
        self._say(text)
        self._keep({"type": "noted", "text": text, "kind": kind})
        self._record()

    def _keep(self, entry: Event) -> None:
        """Add an entry for the history, recording the run before it once its type changes."""
        if self._run and self._run[-1].get("type") != entry.get("type"):
            self._record()
        self._run.append(entry)

    def _record(self) -> None:
        """Record the entries gathered; a history that fails says why, once, and is left."""
        run, self._run = self._run, []
        if (history := self._history) is None:
            return
        for entry in merged(run):
            history.record(entry)
        if history.failed is not None:
            self._history = None
            self._say(history.failed)

    def _answer(self, text: str) -> None:
        """Write the answer to standard output."""
        self._out.write(_final(text))
        self._out.flush()

    def _say(self, line: str) -> None:
        """Write a line to standard error."""
        self._err.write(f"{line}\n")
        self._err.flush()


class HeadlessInput:
    """Implements `input` for a run with one message and nobody to stop it."""

    def __init__(
        self,
        task: str,
        output: HeadlessOutput,
        settle: Callable[[], Awaitable[None]],
        idle: Callable[[], Awaitable[None]],
    ) -> None:
        self._task = task
        self._output = output
        self._settle = settle
        self._idle = idle
        self._given = False

    async def read(self) -> str | None:
        """The task, the first time, once every row is up (an extension's tools with them).

        Read again, the reply to it is over: wait for the sub-agents, list what was refused, and
        end the chat (`None`). A chat row that restarted part-way reads here too, so the task is
        never sent twice.

        Raises:
            Exception: shaped as a recoverable failure (`kind` `unanswered`): the reply did not
                end `answered`.
        """
        if not self._given:
            await self._settle()
            self._given = True  # only now: a read cancelled before this handed nothing out
            self._output.asked(self._task)
            return self._task
        await self._idle()
        self._output.report()
        match self._output.stopped:
            case "answered":
                return None
            case None:
                raise _Unanswered(
                    "the run got no answer: the reply ended before the model answered; what went "
                    "wrong is above"
                )
            case reason:
                raise _Unanswered(f"the run got no answer: the reply ended `{reason}`, not `answered`")

    async def interrupted(self) -> None:
        """Never: nobody is there to press Ctrl-C (a signal ends the whole run)."""
        await asyncio.Event().wait()

    async def closed(self) -> None:
        """Never: nobody is there to leave."""
        await asyncio.Event().wait()


def _nothing() -> None:
    """The remover of what was never shown."""


class HeadlessFrame:
    """Implements `frame` by showing nothing, so the rows that push a status or commands start as
    they do in the app. It holds the roster a headless run waits on."""

    def __init__(self) -> None:
        self._roster: Roster | None = None
        self._changed = asyncio.Event()

    def status(self, field: str, text: str, *shorter: str) -> Remover:
        return _nothing

    def commands(self, specs: Callable[[], Sequence[Mapping[str, Any]]]) -> Remover:
        return _nothing

    def hand(self, roster: Roster) -> Remover:
        """Wait on `roster` until the remover is called."""
        self._roster = roster
        stop = roster.watch(self._changed.set)
        self._changed.set()

        def take() -> None:
            stop()
            if self._roster is roster:
                self._roster = None
            self._changed.set()

        return take

    async def idle(self) -> None:
        """Return once no sub-agent runs (at once when there is no roster)."""
        while self._roster is not None and self._roster.running():
            self._changed.clear()
            await self._changed.wait()
