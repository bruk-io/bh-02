"""A composition on disk, for the tests that boot one the way the CLI does."""

import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

import pytest

# The Python process with no jail, for tests that are not about the jail: brig runs on darwin and on
# Linux with bubblewrap, and a test of a model or a chat row should not depend on the platform.
UNJAILED = '[[plugin]]\nid = "runner"\nuse = "runner:unconfined"\n'

# These tests read the python tool's output and the tool list exactly; the agents row's `agent`
# would be told as a function in the namespace with the first input and offered beside `python`.
# Its own tests are the sub-agents plugin's and the real launch's.
NO_AGENTS = (
    '[[plugin]]\nid = "agents"\nuse = "subagents:parent"\ndisabled = true\n'
    '[[plugin]]\nid = "agents-status"\nuse = "subagents:status"\ndisabled = true\n'
)

# bh-02 has no one-shot chat row, but many of its tests want one: the reply to one prompt (the
# `chat` override's config), recorded rather than drawn, with a failure left to reach `done`.
ONE_REPLY = (
    '[[plugin]]\nid = "chat"\nuse = "fragile:one_reply"\n[[plugin]]\nid = "ui"\nuse = "fragile:recorded_ui"\n'
)

# An importable module of components, named by layer files as `fragile:<component>`.
PLUGIN = '''
import asyncio
import threading
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from bh_02_keys import APPROVAL, ASIDES, DONE, FRAME, HOST, INPUT, LOADER, LOOP, MODEL, OUTPUT, TOOLS
from bh_02_keys import SYSTEM as SYSTEM_PROMPT
from cordis import Context, Inverse, component
from cordis_helpers import configured, dismiss, mounted, while_up
from tui_cordis_plugin import Bridge, TuiOutput


class Slow(Exception):
    def __init__(self) -> None:
        super().__init__("slow down")
        self.kind, self.message = "rate_limit", "slow down"


class Echo:
    async def reply(self, message: str) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text", "text": message}


class Angry:
    async def reply(self, message: str) -> AsyncIterator[dict[str, Any]]:
        raise Slow()
        yield


# Set once a silent input is asked for a line: the chat row is up and reading.
READING = asyncio.Event()


class Silent:
    """An input that never answers, so only a model leaving ends the run."""

    async def read(self) -> str | None:
        READING.set()
        await asyncio.Event().wait()
        return None

    async def interrupted(self) -> None:
        await asyncio.Event().wait()

    async def closed(self) -> None:
        await asyncio.Event().wait()


FIELDS: dict[str, str] = {}


class Pushed:
    """A `frame` (CONTRACTS.md) that records the status fields rows push, in FIELDS, and keeps
    them after their rows leave (so a test can read them once the run is over)."""

    def status(self, field: str, text: str, *shorter: str) -> Any:
        FIELDS[field] = text
        return None

    def commands(self, specs: Any) -> Any:
        return None


class Drop:
    async def show(self, chunks: AsyncIterator[Mapping[str, Any]]) -> None:
        async for _ in chunks:
            pass

    async def notice(self, message: str) -> None: ...

    async def confirm(self, question: Mapping[str, Any]) -> bool:
        return False


class OneMessage:
    """One message, then no more input: an interactive session that ends on its own."""

    def __init__(self) -> None:
        self._sent = False

    async def read(self) -> str | None:
        if self._sent:
            return None
        self._sent = True
        return "hi"

    async def interrupted(self) -> None:
        await asyncio.Event().wait()

    async def closed(self) -> None:
        await asyncio.Event().wait()


class Upper:
    async def reply(self, message: str) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text", "text": message.upper()}


@component(provide=(LOOP,))
def upper_model(ctx: Context, config: object) -> None:
    ctx.set(LOOP, Upper())


# A session a test can pace: the first message at once, the second when SECOND is set.
SECOND = asyncio.Event()
SHOWN: list[str] = []


async def boot_over(loader: Any) -> None:
    """Return once no row is still starting and the boot has found them all up, however long
    that took: what a test does to the rows after this is a change to a running composition."""
    await loader.settle()
    # The boot waits on the rows too, and may resume after this task: give it the loop, so it
    # has looked at the rows before they change. Turns of the loop, not time.
    for _ in range(10):
        await asyncio.sleep(0)


# One for each read a paced input began: a third says the chat row restarted and reads again.
READS: list[None] = []


class Paced:
    def __init__(self, loader: Any) -> None:
        self._sent = 0
        self._loader = loader

    async def read(self) -> str | None:
        """A read cancelled part-way (the chat row restarting) is not a read: nothing is lost."""
        READS.append(None)
        if self._sent == 0:
            await boot_over(self._loader)
            self._sent = 1
            return "one"
        if self._sent == 1:
            await SECOND.wait()
            self._sent = 2
            return "two"
        return None

    async def interrupted(self) -> None:
        await asyncio.Event().wait()

    async def closed(self) -> None:
        await asyncio.Event().wait()


NOTES: list[str] = []
SCRIPT: list[str] = []
# How long the scripted ui waits before each line.
PAUSE = [0.2]


def script(*lines: str, pause: float = 0.2) -> None:
    """What the scripted ui will read, in order, waiting `pause` seconds before each."""
    SCRIPT[:] = lines
    PAUSE[0] = pause


ASKED: list[Mapping[str, Any]] = []
ANSWERS: list[bool] = []


def answers(*these: bool) -> None:
    """What a recording ui says to each question (an input to approve), in order; no after them."""
    ANSWERS[:] = these
    ASKED.clear()


@component(inject=(TOOLS,))
def echo_tool(ctx: Context, config: object) -> Iterator[Inverse]:
    """A layer row's tool, run in bh-02's own process: `echo(text)`."""

    async def run(input: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"content": "echo: " + str(input["text"]), "touched": []}

    spec = {
        "name": "echo",
        "description": "Echo the text.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    }
    yield ctx[TOOLS].register(spec, run, runs="host")


class Record(Drop):
    async def show(self, chunks: AsyncIterator[Mapping[str, Any]]) -> None:
        async for chunk in chunks:
            if chunk.get("type") == "text":
                SHOWN.append(str(chunk["text"]))
            elif chunk.get("type") == "note":
                NOTES.append(str(chunk["text"]))

    async def confirm(self, question: Mapping[str, Any]) -> bool:
        ASKED.append(question)
        return ANSWERS.pop(0) if ANSWERS else False


class Scripted:
    """Reads SCRIPT a line at a time, pausing so a queued restart can land between lines; the
    first once the boot is over, so a `/clear` there is not taken for a row that never started."""

    def __init__(self, loader: Any) -> None:
        self._loader = loader

    async def read(self) -> str | None:
        await boot_over(self._loader)
        await asyncio.sleep(PAUSE[0])
        return SCRIPT.pop(0) if SCRIPT else None

    async def interrupted(self) -> None:
        await asyncio.Event().wait()

    async def closed(self) -> None:
        await asyncio.Event().wait()


@dataclass(frozen=True, slots=True)
class Prompt:
    prompt: str


@component(inject=(LOOP, OUTPUT), provide=(DONE,))
def one_reply(ctx: Context, config: object) -> Iterator[Inverse]:
    """A one-shot chat row: show the reply to `config.prompt`, then done. A failure is not caught:
    it reaches the bootstrap through `done`, the way the chat row's failure does."""
    prompt = configured(config, Prompt, "one_reply").prompt
    task = asyncio.create_task(ctx[OUTPUT].show(ctx[LOOP].reply(prompt)))
    yield while_up(task, lambda error: None)  # whoever awaits `done` gets the error
    ctx.set(DONE, task)


@component(provide=(OUTPUT, FRAME))
def recorded_ui(ctx: Context, config: object) -> None:
    """An output that records, and no input: for a one-shot chat row (`one_reply`)."""
    ctx.set(OUTPUT, Record())
    ctx.set(FRAME, Pushed())


class LetsAll:
    """An `approval` rule that lets every call run unasked, whatever the runner holds."""

    confined = False

    def unasked(self, question: Mapping[str, Any]) -> bool:
        return True


@component(provide=(APPROVAL,))
def lets_all_rule(ctx: Context, config: object) -> None:
    ctx.set(APPROVAL, LetsAll())


class Gone(Record):
    """A recording output whose app has ended: its questions are put to the tui's own `output`,
    which says no to each then."""

    def __init__(self) -> None:
        bridge = Bridge()
        bridge.end()
        self._ui = TuiOutput(lambda message: None, bridge)

    async def confirm(self, question: Mapping[str, Any]) -> bool:
        ASKED.append(question)
        return await self._ui.confirm(question)


@component(provide=(OUTPUT, FRAME))
def gone_ui(ctx: Context, config: object) -> None:
    ctx.set(OUTPUT, Gone())
    ctx.set(FRAME, Pushed())


class Thinking(Record):
    """A recording output whose person takes `hold` seconds over each question that is not a
    limit's, and then says yes; a limit question they answer no at once."""

    def __init__(self, hold: float) -> None:
        self._hold = hold

    async def confirm(self, question: Mapping[str, Any]) -> bool:
        ASKED.append(question)
        if question["name"] == "limit":
            return False
        await asyncio.sleep(self._hold)
        return True


@component(provide=(OUTPUT, FRAME))
def thinking_ui(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(OUTPUT, Thinking(float(config["hold"])))
    ctx.set(FRAME, Pushed())


def shown() -> str:
    """Everything the recording outputs were shown, as one text."""
    return "".join(SHOWN)


@component(inject=(LOADER,), provide=(INPUT, OUTPUT, FRAME))
def scripted_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, Scripted(ctx[LOADER]))
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Record())


@component(inject=(LOADER,), provide=(INPUT, OUTPUT, FRAME))
def paced_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, Paced(ctx[LOADER]))
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Record())


class Counting:
    """A model that says how many user messages it was shown: the conversation, made visible."""

    async def complete(self, messages: Any, tools: Any) -> AsyncIterator[dict[str, Any]]:
        users = [m for m in messages if m["role"] == "user"]
        yield {"type": "text", "text": f"seen {len(users)}"}
        yield {"type": "stop", "reason": "stop"}


@component(provide=(MODEL,))
def counting_model(ctx: Context, config: object) -> None:
    ctx.set(MODEL, Counting())


class Held:
    """A `system` whose every reading waits until `release` is set (10 s at most), as a slow
    section function would, counting the readings begun, how many run now and the most that
    ran at once."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.begun = self.running = self.most = 0
        self._lock = threading.Lock()

    def text(self) -> str:
        with self._lock:
            self.begun += 1
            self.running += 1
            self.most = max(self.most, self.running)
        self.release.wait(10)
        with self._lock:
            self.running -= 1
        return "held"

    def add(self, name: str, section: Any) -> Any:
        return lambda: None

    def touched(self, paths: Any) -> list[Any]:
        return []


HELD = Held()


@component(provide=(SYSTEM_PROMPT,))
def held_system(ctx: Context, config: object) -> None:
    ctx.set(SYSTEM_PROMPT, HELD)


@component(provide=(INPUT, OUTPUT, FRAME))
def one_message_recorded_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, OneMessage())
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Record())


@component(provide=(LOOP,))
def echo_model(ctx: Context, config: object) -> None:
    ctx.set(LOOP, Echo())


@component(inject=(HOST,))
def host_seen(ctx: Context, config: Mapping[str, Any]) -> None:
    """Writes the `host` value's `secrets`, `trusted` and `code` to `config["out"]` as JSON: what
    the jail keeps an input from, as the composition was booted."""
    import json
    from pathlib import Path

    host = ctx[HOST]
    seen = {
        "secrets": list(host.secrets),
        "trusted": list(host.trusted),
        "code": list(host.code),
        "key_envs": {name: list(endpoints) for name, endpoints in host.key_envs.items()},
        "models_file": host.models_file,
    }
    Path(config["out"]).write_text(json.dumps(seen))


@component(provide=(LOOP,))
def angry_model(ctx: Context, config: object) -> None:
    ctx.set(LOOP, Angry())


@component(provide=(LOOP,))
def held_model(ctx: Context, config: object) -> None:
    ctx.set(LOOP, Echo())


@component(provide=(DONE,))
def bad_done_mode(ctx: Context, config: object) -> None:
    """Binds `done` to something that is not awaitable: a contract violation for bh-02's
    own `shell` row (bh_02.bootstrap:_ChatDone), not a shape any chat row should produce."""
    ctx.set(DONE, 42)


@component(inject=(LOADER,))
def fragile_model(ctx: Context, config: object) -> Iterator[Inverse]:
    """Binds the model through a child, then retires that child mid-run: once the chat row is
    reading (`silent_ui`) and no row is still starting, however long the boot took."""
    child = mounted(ctx, held_model)
    loader = ctx[LOADER]

    async def leave() -> None:
        await READING.wait()
        await boot_over(loader)
        await dismiss(child)

    yield while_up(leave(), lambda error: None)


@component(provide=(INPUT, OUTPUT, FRAME))
def silent_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, Silent())
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Drop())


@component(provide=(INPUT, OUTPUT, FRAME))
def one_message_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, OneMessage())
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Drop())


@component()
async def slow_to_start(ctx: Context, config: object) -> None:
    """A row that keeps the boot going well after the other rows are up."""
    await asyncio.sleep(0.1)


@component()
def broken_on_purpose(ctx: Context, config: object) -> None:
    """A row whose setup raises."""
    raise RuntimeError("broken on purpose")


@component()
def heartbeat(ctx: Context, config: object) -> Iterator[Inverse]:
    """Background work owned by a row that is not the chat row: never resolves on its own."""

    async def forever() -> None:
        await asyncio.Event().wait()

    yield while_up(forever(), lambda error: None)


# What the model was last told as the system prompt (the project context and the tool's).
SYSTEM: list[str] = []


@dataclass(frozen=True)
class Inputs:
    code: tuple[str, ...] = ()


class InputScript:
    """A model that acts only in code: it calls each scripted input in turn, through the
    loop (which asks about it when the Python process is unjailed), then shows every result."""

    def __init__(self, inputs: tuple[str, ...]) -> None:
        self._inputs = inputs

    async def complete(self, messages: Any, tools: Any) -> AsyncIterator[dict[str, Any]]:
        SYSTEM[:] = [m["content"] for m in messages if m["role"] == "system"]
        results = [m["content"] for m in messages if m["role"] == "tool"]
        if len(results) < len(self._inputs):
            n = len(results)
            yield {"type": "tool_call", "id": f"c{n}", "name": "python", "input": {"code": self._inputs[n]}}
            yield {"type": "stop", "reason": "tool_use"}
            return
        yield {"type": "text", "text": "".join(f"[{n}] {r}\\n" for n, r in enumerate(results))}
        yield {"type": "stop", "reason": "end_turn"}


@component(provide=(MODEL,))
def input_model(ctx: Context, config: object) -> None:
    ctx.set(MODEL, InputScript(tuple(configured(config, Inputs, "input_model").code)))


class OneInput:
    """A model that asks for one python input, then answers with what the input printed."""

    async def complete(self, messages: Any, tools: Any) -> AsyncIterator[dict[str, Any]]:
        offered = [t["name"] for t in tools]
        results = [m for m in messages if m["role"] == "tool"]
        if not results:
            yield {"type": "tool_call", "id": "c1", "name": "python", "input": {"code": "print(6 * 7)"}}
            yield {"type": "stop", "reason": "stop"}
            return
        yield {"type": "text", "text": f"offered {offered}; the input said {results[-1]['content'].strip()}"}
        yield {"type": "stop", "reason": "stop"}


@component(provide=(MODEL,))
def one_input_model(ctx: Context, config: object) -> None:
    ctx.set(MODEL, OneInput())


def zebra(input: Mapping[str, Any]) -> str:
    """An `asides` function's aside that sorts after memory's (`From ...`)."""
    return "Zebra: another row's aside." if input.get("touched") else ""


@component(inject=(ASIDES,))
def another_aside(ctx: Context, config: object) -> Iterator[Inverse]:
    """A layer's own row adding to `asides`: `zebra`'s aside with each input that opened a file."""
    yield ctx[ASIDES].add(zebra)


# What the compacting model was sent: each request's messages and the names of the tools offered.
SENT: list[tuple[list[dict[str, Any]], list[str]]] = []
# How many usage events the compacting model sends with its summary (a provider may send several).
USAGES: list[int] = [0]


def usages(n: int) -> None:
    USAGES[:] = [n]


class Compacting:
    """A model for /compact: a message `py:CODE` is one python input of CODE, then what it
    printed (`ran: ...`); bh-02 asking for a summary is answered `SUMMARY: x holds 42`; anything
    else is answered with the roles of the messages it was sent."""

    async def complete(self, messages: Any, tools: Any) -> AsyncIterator[dict[str, Any]]:
        SENT.append(([dict(m) for m in messages], [t["name"] for t in tools]))
        last = messages[-1]
        words = str(last["content"]).rpartition("\\n\\n")[2]  # after the date the loop tells first
        if last["role"] == "tool":
            yield {"type": "text", "text": f"ran: {str(last['content']).strip()}"}
        elif str(last["content"]).startswith("(bh-02: the person asked to compact"):
            for _ in range(USAGES[0]):
                yield {"type": "usage", "input_tokens": 10, "output_tokens": 1}
            yield {"type": "text", "text": "SUMMARY: x holds 42"}
        elif words.startswith("py:"):
            code = {"code": words[3:]}
            yield {"type": "tool_call", "id": f"c{len(messages)}", "name": "python", "input": code}
            yield {"type": "stop", "reason": "tool_use"}
            return
        else:
            yield {"type": "text", "text": "roles: " + ",".join(m["role"] for m in messages)}
        yield {"type": "stop", "reason": "end_turn"}


@component(provide=(MODEL,))
def compacting_model(ctx: Context, config: object) -> None:
    ctx.set(MODEL, Compacting())


# Set once the slow summarising model is asked for a summary: the person leaves then.
QUIT = asyncio.Event()
# When they left, by time.monotonic().
QUIT_AT: list[float] = []
# Set when the slow summarising model's summary step is closed.
CLOSED: list[bool] = []


class SlowSummary(Compacting):
    """As `Compacting`, but a summary takes a minute, and the person leaves (QUIT) as soon as it
    is asked for."""

    async def complete(self, messages: Any, tools: Any) -> AsyncIterator[dict[str, Any]]:
        if str(messages[-1]["content"]).startswith("(bh-02: the person asked to compact"):
            QUIT_AT.append(time.monotonic())
            QUIT.set()
            try:
                await asyncio.sleep(60)
            finally:
                CLOSED.append(True)
        async for chunk in super().complete(messages, tools):
            yield chunk


@component(provide=(MODEL,))
def slow_summary_model(ctx: Context, config: object) -> None:
    ctx.set(MODEL, SlowSummary())


class Quitting(Scripted):
    """Reads SCRIPT until the person leaves (QUIT); from then on, as the app's input once it has
    ended (Ctrl-Q, /exit), `read()` is None and `interrupted()` and `closed()` return at once."""

    async def read(self) -> str | None:
        return None if QUIT.is_set() else await super().read()

    async def interrupted(self) -> None:
        await QUIT.wait()

    async def closed(self) -> None:
        await QUIT.wait()


@component(inject=(LOADER,), provide=(INPUT, OUTPUT, FRAME))
def quitting_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, Quitting(ctx[LOADER]))
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Record())


# The type of every event a drawing output was shown, in order.
DRAWN: list[str] = []


class Drawing(Record):
    """A recording output that yields to the event loop after each event, as the app's output does
    while it draws (so a restart queued meanwhile can land mid-answer)."""

    async def show(self, chunks: AsyncIterator[Mapping[str, Any]]) -> None:
        async def drawn() -> AsyncIterator[Mapping[str, Any]]:
            async for chunk in chunks:
                DRAWN.append(str(chunk.get("type")))
                yield chunk
                await asyncio.sleep(0)

        await super().show(drawn())


@component(inject=(LOADER,), provide=(INPUT, OUTPUT, FRAME))
def drawing_ui(ctx: Context, config: object) -> None:
    ctx.set(INPUT, Scripted(ctx[LOADER]))
    ctx.set(FRAME, Pushed())
    ctx.set(OUTPUT, Drawing())
'''


@pytest.fixture(autouse=True)
def _own_models_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test reads a models file of its own (none, unless it writes one), never the
    person's `~/.config/bh-02/models.toml`, and runs no startup file of the person's
    (`~/.config/bh-02/startup.py`) in a Python process."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


class Composition(Protocol):
    def __call__(self, text: str, *, one_reply: bool = False) -> Path: ...


@pytest.fixture
def composition(tmp_path: Path) -> Iterator[Composition]:
    """Writes an importable `fragile` module, and builds layer files that name it."""
    (tmp_path / "fragile.py").write_text(PLUGIN)
    sys.path.insert(0, str(tmp_path))
    written = 0

    def layer(text: str, *, one_reply: bool = False) -> Path:
        """A layer file; every one also puts the Python process in no jail (see UNJAILED) and drops the
        agents row (NO_AGENTS), and
        `one_reply` makes the chat row a one-shot whose reply is recorded (see ONE_REPLY)."""
        nonlocal written
        written += 1
        path = tmp_path / f"layer{written}.toml"
        path.write_text(UNJAILED + NO_AGENTS + (ONE_REPLY if one_reply else "") + text)
        return path

    try:
        yield layer
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("fragile", None)
        shutil.rmtree(tmp_path / "__pycache__", ignore_errors=True)
