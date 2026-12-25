"""An endpoint's `key = { cmd = ... }` or `{ op = ... }`: the key the command prints, what is said when it
gives none (never what it printed), the openai provider keeping its headers for `ttl_ms` and dropping
them when the server refuses them, discovery asking with it, an `op` run as `op read`, a gateway handing
its command to the Claude Code CLI, and a layer's `extra` that may not name a `key`. Each command is a
small shell line printing a stand-in: no real key is ever read.
"""

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from cordis import Context, Inverse, Runtime, component
from cordis_helpers import mounted, while_up
from models_cordis_plugin import (
    Catalog,
    ModelConfig,
    ModelsError,
    Named,
    combined,
    find,
    opened,
    problem,
)
from models_cordis_plugin.claude_code import API_KEY_VARIABLE, TOKEN_VARIABLE
from models_cordis_plugin.claude_code.testing import FakeClaudeCode, FakeStep
from models_cordis_plugin.key import KeySpec
from models_cordis_plugin.openai import OpenAIModel, Reply, headers_for
from models_cordis_plugin.openai.testing import FakeGet, StubServer
from models_cordis_plugin.shell_key import command_key

_TOOL = {"name": "python", "description": "run Python", "parameters": {"type": "object", "properties": {}}}


async def test_the_key_is_what_the_command_prints_trimmed() -> None:
    assert await command_key("work", "printf ' sk-printed \\n'") == "sk-printed"


@pytest.mark.parametrize(
    ("command", "said"),
    [
        ("echo sk-leaked-on-failure; exit 3", "exited with 3"),
        ("true", "printed nothing"),
        ("printf '  \\n'", "printed nothing"),
    ],
)
async def test_a_command_that_gives_no_key_names_itself_never_what_it_printed(
    command: str, said: str
) -> None:
    with pytest.raises(ModelsError) as raised:
        await command_key("work", command)
    message = raised.value.message
    assert raised.value.kind == "authentication_failed" and said in message
    assert f"'work''s key command `{command}`" in message and "Run it in a terminal" in message
    assert "sk-leaked" not in message.replace(command, "")


async def test_a_command_that_runs_past_its_deadline_is_ended_and_said() -> None:
    with pytest.raises(ModelsError, match=r"printed no key within 0\.2 s"):
        await command_key("work", "sleep 5", deadline=0.2)


@contextlib.contextmanager
def _killed(noted: Path) -> Iterator[None]:
    """On the way out, kill the program whose pid a command wrote to `noted`, if it still runs: a
    test that fails leaves no `sleep` behind."""
    try:
        yield
    finally:
        if noted.exists() and (written := noted.read_text().strip()):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(written), signal.SIGKILL)


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _gone(pid: int, within: float = 60.0) -> None:
    """Wait for process `pid` to end: killed, it is there until something reaps it."""
    async with asyncio.timeout(within):
        while _running(pid):
            await asyncio.sleep(0.02)


@pytest.mark.parametrize(
    "command",
    [
        "echo $$ > {pid}; exec sleep 600",  # the shell became the program that waits
        "sleep 600 & echo $! > {pid}; wait",  # the shell waits on a program it started
        "sh -c 'echo $$ > {pid}; exec sleep 600' | cat",  # a pipeline: two programs, neither the shell
    ],
)
async def test_a_row_that_leaves_ends_the_key_command_it_was_waiting_on(tmp_path: Path, command: str) -> None:
    """A stopped reply, and a row leaving, cancel the wait for a key: the command, and what it
    started, end with it, since nothing else holds them."""
    noted = tmp_path / "pid"

    @component()
    def asking(ctx: Context, config: None) -> Iterator[Inverse]:
        yield while_up(command_key("work", command.format(pid=noted)), lambda error: None)

    with _killed(noted):
        rt = Runtime()
        row = mounted(rt.root, asking)
        await rt.settle()
        async with asyncio.timeout(60):
            while not (noted.exists() and noted.read_text().strip()):
                await asyncio.sleep(0.02)
        pid = int(noted.read_text())
        assert _running(pid)
        row.retire()
        await rt.settle()
        await _gone(pid)
    await rt.shutdown()


@pytest.mark.parametrize("cancels", [1, 2])
async def test_a_key_command_cancelled_before_its_start_returned_ends_with_what_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancels: int
) -> None:
    """On a loaded machine the command already runs while bh-02 has yet to hear that it started:
    a cancel then ends what it started too, not the shell alone, and a second cancel while it
    waits for the start changes nothing."""
    noted, real_popen = tmp_path / "pid", subprocess.Popen
    asking: asyncio.Future[str]

    def popen_then_cancel(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        """Start the shell, and cancel the wait once its command runs, before the start returns."""
        shell = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 60
        while not (noted.exists() and noted.read_text().strip()) and time.monotonic() < deadline:
            time.sleep(0.01)
        asking.cancel()
        if cancels == 2:  # on the next pass of the loop, once the wait has taken the first
            asyncio.get_running_loop().call_soon(asking.cancel)
        return shell

    monkeypatch.setattr(subprocess, "Popen", popen_then_cancel)
    asking = asyncio.ensure_future(command_key("work", f"sleep 600 & echo $! > {noted}; wait"))
    with _killed(noted):
        with pytest.raises(asyncio.CancelledError):
            await asking
        monkeypatch.undo()
        await _gone(int(noted.read_text()), within=10)


async def test_a_deadline_is_kept_when_the_command_left_a_program_holding_its_output() -> None:
    async with asyncio.timeout(4):
        with pytest.raises(ModelsError, match=r"printed no key within 0\.5 s"):
            await command_key("work", "sleep 5 & echo sk", deadline=0.5)


# A process of its own with a terminal it controls, as bh-02 has: the session leader takes its stdin
# as the controlling terminal, asks for one key, and says whether the terminal's modes are as before.
_UNDER_A_TERMINAL = textwrap.dedent("""
    import asyncio, fcntl, sys, termios
    from models_cordis_plugin.shell_key import command_key

    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    modes = termios.tcgetattr(0)
    print(asyncio.run(command_key("work", sys.argv[1], deadline=5)))
    print(termios.tcgetattr(0) == modes)
""")


@pytest.mark.parametrize(
    "command",
    [
        "stty -echo < /dev/tty; echo sk-kept",  # changes the terminal's modes
        "head -n 1 /dev/tty; echo sk-kept",  # waits for the person to type
        "sh -c 'stty -echo < /dev/tty'; echo sk-kept",  # a program it starts does
    ],
)
def test_a_command_that_reaches_for_the_terminal_neither_stops_nor_changes_it(command: str) -> None:
    """The command has no controlling terminal. In a background group of bh-02's session it was
    stopped as it touched the terminal (SIGTTIN, SIGTTOU), which no deadline ended: on macOS the
    event loop then blocked for good waiting on the stopped child."""
    master, slave = os.openpty()
    try:
        with subprocess.Popen(
            [sys.executable, "-c", _UNDER_A_TERMINAL, command],
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as host:
            try:
                printed, _ = host.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                host.kill()  # its session goes with it, and the stopped group is hung up and continued
                raise
        assert (host.returncode, printed.decode().split()) == (0, ["sk-kept", "True"])
    finally:
        os.close(master)
        os.close(slave)


async def test_a_command_with_a_stopped_program_is_killed_at_its_deadline(tmp_path: Path) -> None:
    """A stopped program runs no handler, so the whole group is killed."""
    noted = tmp_path / "pid"
    command = f"sleep 600 & kill -STOP $!; echo $! > {noted}; wait"
    with _killed(noted):
        async with asyncio.timeout(4):
            with pytest.raises(ModelsError, match=r"printed no key within 0\.5 s"):
                await command_key("work", command, deadline=0.5)
        await _gone(int(noted.read_text()))


def _named(base_url: str, command: str, ttl_ms: int | None = None) -> Named:
    key = {"cmd": command} | ({"ttl_ms": ttl_ms} if ttl_ms is not None else {})
    endpoint = {"provider": "openai", "base_url": base_url, "key": key}
    found = find(
        "work/stub", combined({"work": {**endpoint, "models": {"stub": {"id": "stub-1"}}}}, "/c/m.toml", {})
    )
    assert found is not None and problem(found) is None
    return found


async def _step(model: OpenAIModel, messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(chunk) async for chunk in model.complete(messages, [_TOOL])]


def _counting(tmp_path: Path, key_file: Path) -> tuple[str, Path]:
    """A command printing `key_file`'s text, and the file each run adds a line to."""
    runs = tmp_path / "runs"
    return f"echo run >> {runs} && cat {key_file}", runs


def _runs(runs: Path) -> int:
    return len(runs.read_text().splitlines()) if runs.exists() else 0


async def test_an_openai_model_sends_the_printed_key_and_runs_the_command_again_after_its_ttl(
    tmp_path: Path,
) -> None:
    key = tmp_path / "key"
    key.write_text("sk-stand-in\n")
    command, runs = _counting(tmp_path, key)
    now = [100.0]
    with StubServer(key="sk-stand-in") as stub:
        async with OpenAIModel(_named(stub.base_url, command, ttl_ms=60_000), clock=lambda: now[0]) as model:
            await _step(model, [{"role": "user", "content": "one"}])
            await _step(model, [{"role": "user", "content": "two"}])
            assert _runs(runs) == 1  # kept for its ttl: the command ran once for both steps
            now[0] += 61
            await _step(model, [{"role": "user", "content": "three"}])
            assert _runs(runs) == 2
    assert [request["authorization"] for request in stub.requests] == ["Bearer sk-stand-in"] * 3


async def test_a_key_with_no_ttl_is_kept_for_300_seconds(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("sk-stand-in\n")
    command, runs = _counting(tmp_path, key)
    now = [100.0]
    with StubServer(key="sk-stand-in") as stub:
        async with OpenAIModel(_named(stub.base_url, command), clock=lambda: now[0]) as model:
            await _step(model, [{"role": "user", "content": "one"}])
            now[0] += 299
            await _step(model, [{"role": "user", "content": "two"}])
            assert _runs(runs) == 1
            now[0] += 2
            await _step(model, [{"role": "user", "content": "three"}])
            assert _runs(runs) == 2


async def test_a_refused_printed_key_is_dropped_and_the_next_step_runs_the_command_again(
    tmp_path: Path,
) -> None:
    key = tmp_path / "key"
    key.write_text("sk-stale\n")
    command, runs = _counting(tmp_path, key)
    with StubServer(key="sk-fresh") as stub:
        async with OpenAIModel(_named(stub.base_url, command)) as model:
            with pytest.raises(ModelsError) as raised:
                await _step(model, [{"role": "user", "content": "one"}])
            assert raised.value.kind == "authentication_failed"
            assert "check what model 'work/stub''s key command prints (run `echo run" in raised.value.message
            assert "sk-stale" not in raised.value.message
            key.write_text("sk-fresh\n")  # the helper has a new key now
            said = await _step(model, [{"role": "user", "content": "two"}])
    assert any(chunk["type"] == "text" for chunk in said) and _runs(runs) == 2


async def test_a_printed_key_a_header_can_not_carry_is_said_without_it() -> None:
    named = _named("http://127.0.0.1:1/v1", "printf 'sk-one\\nsk-two'")
    with pytest.raises(ModelsError) as raised:
        await headers_for(named)
    assert "holds a character a request header can't carry" in raised.value.message
    assert "Run it in a terminal to check what it prints" in raised.value.message
    assert "sk-one" not in raised.value.message.replace("printf 'sk-one\\nsk-two'", "")


@pytest.mark.parametrize("named", ["key", "discover"])
def test_a_layer_s_extra_may_not_name_a_key_or_discover(named: str) -> None:
    table = {
        "provider": "openai",
        "base_url": "https://h/v1",
        "models": {"x": {"id": "x"}},
        named: {"env": "SOME_KEY"} if named == "key" else True,
    }
    (endpoint,) = [m for m in combined({}, "/c/m.toml", {"work": table}) if m.name == "work"]
    assert f"{named} is read only from the models file, never from a layer" in str(problem(endpoint))
    (kept,) = [m for m in combined({"work": table}, "/c/m.toml", {}) if m.name == "work"]
    assert problem(kept) is None  # the same table in the models file is trusted


def test_a_claude_code_gateway_in_a_layer_s_extra_may_not_name_a_key_either() -> None:
    table = {
        "provider": "claude-code",
        "base_url": "https://g/anthropic",
        "key": {"cmd": "print-a-token"},
        "models": {"x": {"id": "x"}},
    }
    (endpoint,) = [m for m in combined({}, "/c/m.toml", {"work": table}) if m.name == "work"]
    assert "key is read only from the models file, never from a layer" in str(problem(endpoint))


@pytest.mark.parametrize(
    ("key", "command"),
    [
        (KeySpec("cmd", "my-token-helper get_token", 600_000), "my-token-helper get_token"),
        (KeySpec("op", "op://work/openrouter/key"), "op read op://work/openrouter/key"),
        (KeySpec("op", "op://work/my vault/key; rm -rf x"), "op read 'op://work/my vault/key; rm -rf x'"),
        (KeySpec("env", "OPENROUTER_API_KEY"), None),
    ],
)
def test_a_source_s_command_is_the_cmd_or_op_read_of_the_reference_quoted(
    key: KeySpec, command: str | None
) -> None:
    assert key.command == command


async def test_an_op_key_runs_op_read_as_the_person_and_sends_what_it_prints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stand-in `op` on PATH (the real one needs the person's vault) that prints a key for its
    one reference and nothing for another."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    op = bin_dir / "op"
    op.write_text('#!/bin/sh\n[ "$1 $2" = "read op://work/openrouter/key" ] && echo sk-from-op\n')
    op.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    endpoint = {
        "provider": "openai",
        "base_url": "https://h/v1",
        "key": {"op": "op://work/openrouter/key"},
        "models": {"x": {"id": "x"}},
    }
    named = find("work/x", combined({"work": endpoint}, "/c/m.toml", {}))
    assert named is not None and problem(named) is None
    assert (await headers_for(named))["Authorization"] == "Bearer sk-from-op"


@pytest.mark.parametrize(
    ("key", "helper", "ttl"),
    [
        ({"cmd": "print-a-token", "ttl_ms": 60_000}, "print-a-token", "60000"),
        ({"op": "op://work/gateway/key"}, "op read op://work/gateway/key", None),
    ],
)
async def test_a_gateway_hands_its_command_and_ttl_to_the_claude_code_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: dict[str, Any], helper: str, ttl: str | None
) -> None:
    """`cmd` goes to the CLI as it is, `op` as `op read`, `ttl_ms` as the helper's TTL; bh-02 runs neither
    and the token's variable is empty for that CLI."""
    models = tmp_path / "models.toml"
    models.write_text(_toml(key))
    started: list[FakeClaudeCode] = []

    def open_(options: Any) -> FakeClaudeCode:
        started.append(FakeClaudeCode(options, [FakeStep([{"type": "text", "text": "Hello"}])]))
        return started[-1]

    monkeypatch.setattr("models_cordis_plugin.claude_code.provider.ClaudeSDKClient", open_)
    config = ModelConfig(default="work/x", models=str(models), state=str(tmp_path / "state"))
    async with opened(config) as model:
        [chunk async for chunk in model.complete([{"role": "user", "content": "hi"}], [])]
    (fake,) = started
    settings = json.loads(fake.options.settings)
    assert settings["apiKeyHelper"] == helper
    assert settings["env"].get("CLAUDE_CODE_API_KEY_HELPER_TTL_MS") == ttl
    assert fake.options.env[TOKEN_VARIABLE] == ""


async def test_an_api_key_endpoint_s_base_url_reaches_the_cli_with_the_key_bh_02_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`auth = "api-key"` with a `base_url`: the CLI's settings layer names the URL and no helper, and
    the key bh-02 read goes to the CLI's own environment as ANTHROPIC_API_KEY, the token's empty."""
    models = tmp_path / "models.toml"
    models.write_text(
        '[api]\nprovider = "claude-code"\nauth = "api-key"\nbase_url = "https://api.anthropic.com"\n'
        'key = { env = "BH_TEST_API_KEY" }\nexperimental_betas = false\n'
        '[api.models.x]\nid = "claude-sonnet-5-5"\n'
    )
    monkeypatch.setenv("BH_TEST_API_KEY", "sk-ant-stand-in")
    started: list[FakeClaudeCode] = []

    def open_(options: Any) -> FakeClaudeCode:
        started.append(FakeClaudeCode(options, [FakeStep([{"type": "text", "text": "Hello"}])]))
        return started[-1]

    monkeypatch.setattr("models_cordis_plugin.claude_code.provider.ClaudeSDKClient", open_)
    config = ModelConfig(default="api/x", models=str(models), state=str(tmp_path / "state"))
    async with opened(config) as model:
        [chunk async for chunk in model.complete([{"role": "user", "content": "hi"}], [])]
    (fake,) = started
    assert json.loads(fake.options.settings) == {
        "env": {
            "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
            "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
        }
    }
    assert fake.options.env[API_KEY_VARIABLE] == "sk-ant-stand-in"
    assert fake.options.env[TOKEN_VARIABLE] == ""


def _toml(key: Mapping[str, Any]) -> str:
    """A models file with the gateway `work` whose key is `key`."""
    written = ", ".join(f"{source} = {json.dumps(value)}" for source, value in key.items())
    return (
        '[work]\nprovider = "claude-code"\nbase_url = "https://g/anthropic"\n'
        f'key = {{ {written} }}\n[work.models.x]\nid = "claude-opus-5-5"\n'
    )


class _Entry:
    def __init__(self, config: dict[str, Any]) -> None:
        self.id, self.url, self.config = "model", "models:model", config


class _Loader:
    def __init__(self, entry: _Entry) -> None:
        self.entry = entry

    def entries(self) -> list[_Entry]:
        return [self.entry]


async def test_discovery_asks_with_the_key_the_command_prints(tmp_path: Path) -> None:
    models = tmp_path / "models.toml"
    models.write_text(
        '[work]\nprovider = "openai"\nbase_url = "https://h/v1"\ndiscover = true\n'
        'key = { cmd = "printf sk-stand-in" }\n[work.models.named]\nid = "m-named"\n'
    )
    get = FakeGet({"https://h/v1/models": Reply(200, b'{"data": [{"id": "m-named"}, {"id": "m-listed"}]}')})
    values = Catalog(_Loader(_Entry({"models": str(models)})), get=get)
    await values.refresh()
    ((url, headers),) = get.calls
    assert url == "https://h/v1/models" and headers["Authorization"] == "Bearer sk-stand-in"
    # the named model first, then what the server listed that no named model already is
    assert [m["name"] for m in values.listed()] == ["work/named", "work/m-listed"]
