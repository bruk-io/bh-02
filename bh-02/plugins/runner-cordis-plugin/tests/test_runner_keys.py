"""`runner:unconfined` keeps out the key variables `host.key_envs` names, which covers a models
file the model row names: asked at each start, and kept out once seen."""

import asyncio
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from bh_02_keys import HOST, RUNNER
from runner_cordis_plugin import Runner, unconfined
from runner_cordis_plugin.testing import BroughtUp

_LISTEN_AND_LIST = """
import json, os, socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[1])
server.listen(4)
with open(sys.argv[2], "w") as out:
    json.dump(sorted(os.environ), out)
while True:
    time.sleep(0.1)
"""


@dataclass
class _Host:
    key_envs: dict[str, tuple[str, ...]] = field(default_factory=dict)


async def _names(runner: Runner, project: Path) -> list[str]:
    """The names in the environment of a program `runner` starts."""
    seen = project / "env.json"
    project.mkdir()

    def argv(endpoint: str) -> list[str]:
        return [sys.executable, "-I", "-c", _LISTEN_AND_LIST, endpoint, str(seen)]

    started = await runner.start(argv, cwd=str(project))
    try:
        async with asyncio.timeout(10):
            while not (seen.exists() and seen.read_text().endswith("]")):
                await asyncio.sleep(0.02)
        names: list[str] = json.loads(seen.read_text())
        return names
    finally:
        await started.stop()


async def test_the_unconfined_row_keeps_out_what_the_host_names_at_each_start(
    brought_up: BroughtUp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BH02_NAMED_KEY", "stand-in-key")
    monkeypatch.setenv("BH02_LATER_KEY", "stand-in-later-key")
    host = _Host({"BH02_NAMED_KEY": ("api",)})
    given: Mapping[object, object] = {HOST: host}
    runner = await brought_up(unconfined, RUNNER, given)  # type: ignore[arg-type]

    first = await _names(runner, tmp_path / "first")
    assert "BH02_NAMED_KEY" not in first and "BH02_LATER_KEY" in first and "PATH" in first

    host.key_envs = {"BH02_LATER_KEY": ("later",)}
    second = await _names(runner, tmp_path / "second")
    assert "BH02_NAMED_KEY" not in second  # once a key, still in bh-02's environment
    assert "BH02_LATER_KEY" not in second
