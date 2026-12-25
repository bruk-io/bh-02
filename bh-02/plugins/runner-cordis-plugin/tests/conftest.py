"""What every test of the jail starts from."""

from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from cordis import Component, Context, Fiber, Key, Runtime, component
from runner_cordis_plugin.testing import BroughtUp


def _providing(key: Key[Any], value: object) -> Component[None]:
    @component(provide=(key,), name=f"given:{key.name}")
    def given(ctx: Context, config: None) -> None:
        ctx.set(key, value)

    return given


@pytest.fixture
async def brought_up() -> AsyncIterator[BroughtUp]:
    """Bring a row up in a runtime of its own, over the values given for the keys it reads, and
    answer what it bound under `made`; a row that failed raises what it failed with. The runtimes
    are shut down when the test ends."""
    runtimes: list[Runtime] = []

    async def up(
        row: Component[Any], made: Key[Any], given: Mapping[Key[Any], object], config: object = None
    ) -> Any:
        rt = Runtime()
        runtimes.append(rt)
        for key, value in given.items():
            rt.root.use(_providing(key, value))
        fiber = rt.root.use(row, config)
        await rt.settle()
        assert isinstance(fiber, Fiber)
        if fiber.outcome is not None:
            raise fiber.outcome
        bound = rt.root.get(made)
        assert bound is not None, f"{row.name} bound nothing under {made.name!r}"
        return bound

    yield up
    for rt in runtimes:
        await rt.shutdown()


@pytest.fixture(autouse=True)
def _a_jail_config_home_of_its_own(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Some tests start a real Python process, whose default `startup` runs the person's own
    `$XDG_CONFIG_HOME/bh-02/startup.py` first: every test starts with the variable naming an empty
    directory of its own, so none runs the developer's file (its aside would come before what the
    test reads)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))


@pytest.fixture(autouse=True)
def _a_state_home_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A jail keeps its scratch directory under `$XDG_STATE_HOME/bh-02/jails`: every test names a
    directory of its own, so none writes the person's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
