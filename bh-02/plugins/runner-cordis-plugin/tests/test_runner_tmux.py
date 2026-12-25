"""`TMUX` and `TMUX_PANE` reach no program the runner starts: not under the confined runner (its
environment is an allowlist) and not under the unconfined one (`--no-jail`, which passes the rest
of bh-02's environment). Nor does the Claude Code token (`CLAUDE_CODE_OAUTH_TOKEN`, which the
person exports for a claude-code endpoint's `key`): it goes to the Claude Code CLI alone. A model's
provider key in bh-02's environment reaches no confined program. It reaches an unconfined one
only when the models file doesn't name its variable as a key source (`key = { env = ... }`):
`--no-jail` scrubs those, and Claude's and tmux's variables. A program that lists its environment is
started in each, from a process that has them set (stand-in values: never a real credential)."""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from runner_cordis_plugin import BrigConfig, BrigJail, Unjailed

# Listens on argv[1], so the runner sees it up; writes its environment's names to argv[2].
_LISTEN_AND_LIST = """
import json, os, socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[1])
server.listen(4)
with open(sys.argv[2], "w") as out:
    json.dump({"TMUX": os.environ.get("TMUX"), "TMUX_PANE": os.environ.get("TMUX_PANE"),
               "PATH": os.environ.get("PATH") is not None, "names": sorted(os.environ)}, out)
while True:
    time.sleep(0.1)
"""


@dataclass(frozen=True)
class _Host:
    paths: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    trusted: tuple[str, ...] = ()
    code: tuple[str, ...] = ()
    auto_memory: str = ""


@pytest.fixture(autouse=True)
def _keys_exported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "stand-in-token")
    monkeypatch.setenv("OPENROUTER_API_KEY", "stand-in-key")


@pytest.fixture(autouse=True)
def _inside_tmux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMUX", "/tmp/tmux-0/default,123,0")
    monkeypatch.setenv("TMUX_PANE", "%7")


async def _environment_of(
    start: Callable[[Callable[[str], list[str]], str], Awaitable[Any]], project: Path
) -> Any:
    """The environment a program the runner starts sees."""
    seen = project / "env.json"

    def argv(endpoint: str) -> list[str]:
        return [sys.executable, "-I", "-c", _LISTEN_AND_LIST, endpoint, str(seen)]

    started = await start(argv, str(project))
    try:
        for _ in range(200):
            if seen.exists() and seen.read_text().endswith("}"):
                break
            await asyncio.sleep(0.05)
        return json.loads(seen.read_text())
    finally:
        await started.stop()


async def test_the_unconfined_runner_starts_programs_without_tmux_s_variables(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await Unjailed().start(argv, cwd=cwd)

    seen = await _environment_of(start, project)
    assert seen["TMUX"] is None and seen["TMUX_PANE"] is None
    assert seen["PATH"]  # the rest of bh-02's environment still passes


async def test_the_unconfined_runner_keeps_the_claude_token_out_and_passes_provider_keys(
    tmp_path: Path,
) -> None:
    """`--no-jail`: the model's code can read a provider key in bh-02's environment that no
    endpoint of a models file names (there is none here; the docs say so), but never the Claude
    Code token, which only the CLI child gets."""
    project = tmp_path / "project"
    project.mkdir()

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await Unjailed().start(argv, cwd=cwd)

    seen = await _environment_of(start, project)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in seen["names"]
    assert "OPENROUTER_API_KEY" in seen["names"]


def _models_file(text: str) -> None:
    """The person's models file, in the `$XDG_CONFIG_HOME` of the test's own (conftest)."""
    path = Path(os.environ["XDG_CONFIG_HOME"], "bh-02", "models.toml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


_KEYED = """
default = "api/sonnet"

[api]
provider = "claude-code"
auth = "api-key"
key = { env = "BH02_ANTHROPIC_API_KEY" }
models = { sonnet = { id = "sonnet" } }

[openrouter]
provider = "openai"
base_url = "https://openrouter.example/v1"
key = { env = "OPENROUTER_API_KEY" }

[local]
provider = "openai"
base_url = "http://localhost:1/v1"
key = { cmd = "print-a-key" }
"""


async def test_the_unconfined_runner_keeps_out_the_variables_the_models_file_reads_keys_from(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TASK-0171: `key = { env = "NAME" }` makes NAME a key, whatever it is called, so no program the
    runner starts gets it. A variable no endpoint names still passes."""
    monkeypatch.setenv("BH02_ANTHROPIC_API_KEY", "stand-in-api-key")
    monkeypatch.setenv("OPENAI_API_KEY", "stand-in-unnamed-key")
    _models_file(_KEYED)

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await Unjailed().start(argv, cwd=cwd)

    seen = await _environment_of(start, tmp_path)
    assert "BH02_ANTHROPIC_API_KEY" not in seen["names"]
    assert "OPENROUTER_API_KEY" not in seen["names"]
    assert "OPENAI_API_KEY" in seen["names"] and seen["PATH"]


async def test_the_unconfined_runner_reads_the_models_file_at_each_start_and_forgets_no_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An endpoint written mid-session is withheld from the next start, and a variable once named
    stays withheld when the file no longer names it, or can't be read: it is still in bh-02's
    environment, and still a key."""
    monkeypatch.setenv("BH02_ANTHROPIC_API_KEY", "stand-in-api-key")
    runner = Unjailed()

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await runner.start(argv, cwd=cwd)

    async def names(run: str) -> list[str]:
        project = tmp_path / run
        project.mkdir()
        return (await _environment_of(start, project))["names"]

    assert "BH02_ANTHROPIC_API_KEY" in await names("before")  # no file names it yet
    _models_file(_KEYED)
    assert "BH02_ANTHROPIC_API_KEY" not in await names("named")
    _models_file("not [toml")
    assert "BH02_ANTHROPIC_API_KEY" not in await names("broken")


async def test_the_confined_runner_starts_programs_without_tmux_s_variables(tmp_path: Path) -> None:
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").exists():
        pytest.skip(
            "the confined runner jails only on Linux with /usr/bin/bwrap (darwin has no brig jail yet)"
        )
    project = tmp_path / "project"
    project.mkdir()
    jail = BrigJail(BrigConfig(), _Host())

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await jail.start(argv, cwd=cwd)

    seen = await _environment_of(start, project)
    assert seen["TMUX"] is None and seen["TMUX_PANE"] is None
    assert seen["PATH"]


async def test_the_confined_runner_passes_neither_the_claude_token_nor_a_provider_key(tmp_path: Path) -> None:
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").exists():
        pytest.skip(
            "the confined runner jails only on Linux with /usr/bin/bwrap (darwin has no brig jail yet)"
        )
    project = tmp_path / "project"
    project.mkdir()
    jail = BrigJail(BrigConfig(), _Host())

    async def start(argv: Callable[[str], list[str]], cwd: str) -> Any:
        return await jail.start(argv, cwd=cwd)

    seen = await _environment_of(start, project)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in seen["names"] and "OPENROUTER_API_KEY" not in seen["names"]
