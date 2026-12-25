"""One row brought up in a runtime of its own, over values it is given."""

from collections.abc import Callable
from typing import Any

import pytest

from cordis import Component, Context, Key, Runtime, component


def _providing(key: Key[Any, Any], value: object) -> Component[None]:
    @component(provide=(key,), name=f"given:{key.name}")
    def given(ctx: Context, config: None) -> None:
        ctx.set(key, value)

    return given


async def _brought_up[C](
    row: Component[C], given: dict[Key[Any, Any], object] | None = None, config: C | None = None
) -> tuple[Runtime, Any]:
    rt = Runtime()
    for key, value in (given or {}).items():
        rt.root.use(_providing(key, value))
    fiber: Any = rt.root.use(row, config)
    await rt.settle()
    if fiber.outcome is not None:
        await rt.shutdown()
        raise fiber.outcome
    return rt, fiber


@pytest.fixture
def brought_up() -> Callable[..., Any]:
    """`await brought_up(row, given, config)`: the runtime (the caller shuts it down) and the
    row's fiber, settled. A row that failed raises what it failed with."""
    return _brought_up
