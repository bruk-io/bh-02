"""`!COMMAND` asks `host.key_envs` for each command, so a key variable named mid-session is out."""

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from bh_02_keys import COMMANDS, HOST
from commands_cordis_plugin import registry, shell_command
from cordis import Context, Runtime, component

_LIST = "import os; print([n for n in sorted(os.environ) if n in ('BH02_FIRST_KEY', 'BH02_LATER_KEY')])"
_PRINT = f'!{sys.executable} -c "{_LIST}"'


@dataclass
class _Host:
    key_envs: Mapping[str, Sequence[str]] = field(default_factory=dict)


async def test_each_command_lacks_what_the_models_files_name_now_and_named_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BH02_FIRST_KEY", "stand-in-first")
    monkeypatch.setenv("BH02_LATER_KEY", "stand-in-later")
    host = _Host({"BH02_FIRST_KEY": ("api",)})

    @component(provide=(HOST,))
    def provides(ctx: Context, config: None) -> None:
        ctx.set(HOST, host)

    rt = Runtime()
    try:
        rt.root.use(registry)
        rt.root.use(provides)
        rt.root.use(shell_command, {"cwd": str(tmp_path), "shell": "/bin/sh"})
        await rt.settle()
        commands = rt.root.get(COMMANDS)
        assert commands is not None

        async def printed() -> str:
            answer = await commands.run(_PRINT)
            return str(answer[0]["text"]).splitlines()[0]

        assert await printed() == "['BH02_LATER_KEY']"
        host.key_envs = {"BH02_LATER_KEY": ("later",)}
        assert await printed() == "[]"
    finally:
        await rt.shutdown()
