"""The `tools` value: the tools rows offer the model, a broker (paper 6.2).

A tool is a standard tool spec (`name`, `description`, `parameters`, a JSON Schema) and an async
function that runs a call: given the call's input, it returns what the model reads
(`{"content": str, "touched": [path, ...]}`, the files the call opened). A row with a tool to
offer yields `tools.register(spec, run)`, so the tool leaves with the row; the loop offers
every registered spec and runs each call through the tool its name has. CodeAct's `python` is one
registration (the python row's), not something the loop knows of.

A registration also says where its calls run (`runs`: "jail", in the runner's jail, which
`approval` decides about by whether it confines; "harness", bh-02's own tool acting only on the
jail and bh-02's own state, decided the same way; "memory", bh-02's own tool writing only beneath
the auto memory directory, which `approval` never asks about; "host", bh-02's own process, which
it always puts to the person) and how a call is put to the person (`show(input) -> {"title", "lines",
"language"}`; without one, the tool's name and its input as JSON).

A tool whose calls may go on too long registers `seconds`, how long one runs before the loop asks
the person whether it goes on, and `end`, which stops a call that may not: the call then answers
with what it has. 0 seconds, the default, is no limit.

The specs are given in name order (`specs`), never in the order rows registered them: a row that
registers again after a restart (the python row's, on `/clear`) gives the same list, which is the
start of what a model server caches. A name is one tool; a second registration of it raises.

A tool can also be called from inside another tool's call: an input calls `tools.NAME(...)` in
the Python process. Such a call goes the way the model's own does, put to `approval` and followed
by what `asides` say, so the loop serves it (`serve`, the loop row's) and the broker passes it on
(`call`); with no loop serving, it fails, saying so.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from cordis_helpers import Registry

__all__ = ["HARNESS", "HOST", "JAIL", "MEMORY", "ToolBroker"]

type Json = Mapping[str, Any]

JAIL = "jail"  # a call runs in the runner's jail: asked about only when the runner does not confine
# bh-02's own tool, acting only on the session's jail and bh-02's own state: asked about only when
# the runner does not confine
HARNESS = "harness"
# bh-02's own tool that writes only beneath the auto memory directory, through no link: never asked
# about (what that is safe: `approval`'s docstring)
MEMORY = "memory"
HOST = "host"  # a call runs in bh-02's own process: always put to the person
_WHERE = (JAIL, HARNESS, MEMORY, HOST)


@dataclass(frozen=True, slots=True)
class _Tool:
    """One registration: the spec the model is offered, the function that runs a call, where a
    call runs (`runs`), how one is put to the person (`show`, None for the loop's own way), and
    the seconds one runs before the person is asked (`seconds`, 0 for no limit) with what ends one
    that may not go on (`end`)."""

    spec: Json
    run: Callable[[Json], Awaitable[Json]]
    runs: str = JAIL
    show: Callable[[Json], Json] | None = None
    seconds: float = 0
    end: Callable[[], None] | None = None


type Call = Callable[[str, Json], Awaitable[Json]]


class ToolBroker:
    """Implements `tools` (CONTRACTS.md: tools)."""

    def __init__(self) -> None:
        self._tools: Registry[_Tool] = Registry("tool")
        self._serving: Registry[Call] = Registry("loop serving calls")
        # set when a tool comes or goes, then replaced: what `ready` waits on
        self._changed = asyncio.Event()

    def register(
        self,
        spec: Json,
        run: Callable[[Json], Awaitable[Json]],
        *,
        runs: str = JAIL,
        show: Callable[[Json], Json] | None = None,
        seconds: float = 0,
        end: Callable[[], None] | None = None,
    ) -> Callable[[], None]:
        """Offer the model a tool: `spec`, a standard tool spec named by its `name`, and `run`,
        which runs a call; returns its remover. A row yields one, so the tool leaves with it."""
        name = spec.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(
                f"a tool's spec needs a `name`, the text the model calls it by; this one has {name!r}"
            )
        if runs not in _WHERE:
            raise ValueError(
                f"the tool {name!r} says its calls run in {runs!r}; say {JAIL!r} (in the runner's "
                f"jail), {HARNESS!r} (bh-02's own tool acting only on the jail and bh-02's own state), "
                f"{MEMORY!r} (bh-02's own tool writing only the auto memory directory, never asked) or "
                f"{HOST!r} (in bh-02's own process, every call put to the person)"
            )
        if not seconds >= 0:
            raise ValueError(
                f"the tool {name!r} has `seconds` {seconds!r}; give it how long a call runs before the "
                "person is asked whether it goes on, or 0 for no limit"
            )
        if seconds and end is None:
            raise ValueError(
                f"the tool {name!r} has a time limit (`seconds`) but no `end`; give it `end`, a function "
                "that stops the running call, which then answers with what it has"
            )
        remove = self._tools.register(name, _Tool(spec, run, runs, show, seconds, end))
        self._now_changed()

        def removed() -> None:
            remove()
            self._now_changed()

        return removed

    def specs(self) -> list[Json]:
        """Every registered tool's spec, in name order: what the model is offered."""
        return [tool.spec for _, tool in sorted(self._tools, key=lambda named: named[0])]

    def get(self, name: str) -> _Tool | None:
        """The tool registered under `name`, or None."""
        return self._tools.get(name)

    async def ready(self, names: Iterable[str], timeout: float) -> tuple[str, ...]:
        """Wait up to `timeout` seconds for every one of `names` to be registered; the ones still
        missing then (empty: all are)."""
        wanted = tuple(names)
        loop = asyncio.get_running_loop()
        until = loop.time() + timeout
        while missing := tuple(name for name in wanted if name not in self._tools):
            left = until - loop.time()
            if left <= 0:
                return missing
            with contextlib.suppress(TimeoutError):  # then `left` is spent: the loop says what is missing
                await asyncio.wait_for(self._changed.wait(), left)
        return ()

    def serve(self, call: Call) -> Callable[[], None]:
        """Have `call(name, input)` run each call a tool's own call makes (`call`), the way the
        model's calls run: the loop row's, one at a time (a second raises). Returns its remover."""
        return self._serving.register("loop", call)

    async def call(self, name: str, input: Json) -> Json:
        """Run the tool `name` with `input` as the loop runs a call (the `serve`d function),
        answering `{"content": str, "failed": bool}`: what the caller reads, and whether it is
        the call's result or why it did not run or failed."""
        serving = self._serving.get("loop")
        if serving is None:
            return {"content": f"error: no conversation is running to call {name} in", "failed": True}
        return await serving(name, input)

    def _now_changed(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()
