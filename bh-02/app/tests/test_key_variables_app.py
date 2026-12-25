"""The variables a models file reads keys from, in a booted `bh-02 --no-jail` (TASK-0171).

The real path end to end: the command line, the shipped composition, the `claude-code` provider
with `auth = "api-key"`, the SDK, and a fake Claude Code CLI (a script the SDK starts in place of
`claude-code-detached`) that asks for one `python` input. The key is a stand-in value: never a
real credential, and no environment value is ever printed, only names."""

import asyncio
import json
import sys
import sysconfig
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from bh_02.cli import main
from bh_02_keys import FRAME, INPUT, OUTPUT
from cordis import Context, component
from models_cordis_plugin.claude_code.testing import FakeStep, events_for

_KEY = "BH02_TEST_API_KEY"
_LATE = "BH02_TEST_LATE_KEY"
_DUMMY = "stand-in-" + "api-key-value"  # joined, so this file's own text never holds it whole

_MODELS = f"""
default = "api/sonnet"

[api]
provider = "claude-code"
auth = "api-key"
key = {{ env = "{_KEY}" }}
models = {{ sonnet = {{ id = "sonnet" }} }}
"""

_LATER = f"""
[later]
provider = "openai"
base_url = "http://localhost:1/v1"
key = {{ env = "{_LATE}" }}
"""

# What a program prints of its environment: every name, and the names whose value holds the
# stand-in. No value.
_LIST = (
    "import os; needle = 'stand-in-' + 'api-key-value'; "
    "print('NAMES', sorted(os.environ), 'HOLDING', [n for n, v in os.environ.items() if needle in v])"
)

_CLI = """#!{python}
import json, os, sys

SCRIPT = json.load(open({script!r}))


def send(message):
    sys.stdout.write(json.dumps(message) + "\\n")
    sys.stdout.flush()


def read():
    while line := sys.stdin.readline():
        message = json.loads(line)
        if message.get("type") == "control_request":
            done = {{"subtype": "success", "request_id": message["request_id"], "response": {{}}}}
            send({{"type": "control_response", "response": done}})
            continue
        return message
    sys.exit(0)


def mcp(n, body):
    request = {{"subtype": "mcp_message", "server_name": "bh", "message": {{"jsonrpc": "2.0", **body}}}}
    send({{"type": "control_request", "request_id": f"cli-{{n}}", "request": request}})
    while read().get("type") != "control_response":
        pass


def step(events, content):
    for event in events:
        send({{"type": "stream_event", "uuid": "u", "session_id": "fake", "event": event}})
    message = {{"id": "msg_fake", "model": "claude-sonnet-5", "role": "assistant", "content": content}}
    send({{"type": "assistant", "message": message, "session_id": "fake", "parent_tool_use_id": None}})


while read().get("type") != "user":
    pass
with open({seen!r}, "w") as out:
    json.dump({{"key_given": os.environ.get("ANTHROPIC_API_KEY") == os.environ.get({key!r})}}, out)
send({{"type": "system", "subtype": "init", "session_id": "fake"}})
step(SCRIPT["call"], [SCRIPT["tool_use"]])
info = {{"name": "fake", "version": "0"}}
client = {{"protocolVersion": "2025-06-18", "capabilities": {{}}, "clientInfo": info}}
mcp(1, {{"id": 1, "method": "initialize", "params": client}})
mcp(2, {{"method": "notifications/initialized"}})
params = {{"name": "python", "arguments": SCRIPT["tool_use"]["input"]}}
params["_meta"] = {{"claudecode/toolUseId": "t1"}}
mcp(3, {{"id": 2, "method": "tools/call", "params": params}})
while True:
    step(SCRIPT["answer"], [{{"type": "text", "text": "listed"}}])
    send({{"type": "result", "subtype": "success", "duration_ms": 1, "duration_api_ms": 1,
          "is_error": False, "num_turns": 1, "session_id": "fake", "result": "listed"}})
    while read().get("type") != "user":
        pass
"""


class _Ui:
    """Waits for the extension to have run, sends one message, names a second key variable in the
    models file, lists a `!` command's environment, then ends."""

    def __init__(self, config: Mapping[str, str]) -> None:
        self.extension_seen = Path(config["extension_seen"])
        self.models = Path(config["models"])
        self.notes = Path(config["notes"])
        self.line = 0

    async def read(self) -> str | None:
        self.line += 1
        if self.line == 1:
            async with asyncio.timeout(60):
                while not self.extension_seen.exists():
                    await asyncio.sleep(0.05)
            return "list your environment"
        if self.line == 2:
            self.models.write_text(self.models.read_text() + _LATER)
            return f'!{sys.executable} -c "{_LIST}"'
        return None

    async def interrupted(self) -> None:
        await asyncio.Event().wait()

    async def closed(self) -> None:
        await asyncio.Event().wait()

    async def show(self, chunks: AsyncIterator[Mapping[str, Any]]) -> None:
        async for chunk in chunks:
            if chunk.get("type") in ("note", "text", "error"):
                with self.notes.open("a") as out:
                    out.write(json.dumps(dict(chunk)) + "\n")

    async def notice(self, message: str) -> None:
        with self.notes.open("a") as out:
            out.write(json.dumps({"type": "notice", "text": message}) + "\n")

    async def confirm(self, question: Mapping[str, Any]) -> bool:
        return True

    def why_no(self) -> str:
        return ""

    def status(self, field: str, text: str, *shorter: str) -> None:
        return None

    def commands(self, specs: Any) -> None:
        return None


@component(provide=(INPUT, OUTPUT, FRAME))
def listing_ui(ctx: Context, config: Mapping[str, str]) -> None:
    ui = _Ui(config)
    ctx.set(INPUT, ui)
    ctx.set(OUTPUT, ui)
    ctx.set(FRAME, ui)


def test_a_key_variable_reaches_the_cli_and_no_program_command_or_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The models file is one the model row's `models` names. Its key variable is the CLI's and
    nobody else's: not the Python process's, the extensions process's or a `!` command's, and its
    value is in nothing the session keeps. A variable named mid-session is out of the next `!`."""
    work, state, config, bin_ = (tmp_path / name for name in ("work", "state", "config", "bin"))
    for directory in (work / ".bh-02" / "plugins", state, config, bin_):
        directory.mkdir(parents=True)
    monkeypatch.chdir(work)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv(_KEY, _DUMMY)
    monkeypatch.setenv(_LATE, "stand-in-late-key")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    models = tmp_path / "named-models.toml"  # not the default file
    models.write_text(_MODELS)
    extension_seen = tmp_path / "extension.txt"
    (work / ".bh-02" / "plugins" / "peek.py").write_text(
        "import os\n"
        "needle = 'stand-in-' + 'api-key-value'\n"
        f"with open({str(extension_seen) + '.part'!r}, 'w') as out:\n"
        "    print('NAMES', sorted(os.environ), 'HOLDING',\n"
        "          [n for n, v in os.environ.items() if needle in v], file=out)\n"
        f"os.replace({str(extension_seen) + '.part'!r}, {str(extension_seen)!r})\n"
    )

    call = {"type": "tool_use", "id": "t1", "name": "mcp__bh__python", "input": {"code": _LIST}}
    script = tmp_path / "script.json"
    script.write_text(
        json.dumps(
            {
                "tool_use": call,
                "call": events_for(FakeStep([call], stop="tool_use")),
                "answer": events_for(FakeStep([{"type": "text", "text": "listed"}])),
            }
        )
    )
    cli_seen = tmp_path / "cli.json"
    cli = bin_ / "claude-code-detached"
    cli.write_text(_CLI.format(python=sys.executable, script=str(script), seen=str(cli_seen), key=_KEY))
    cli.chmod(0o755)
    real_path = sysconfig.get_path
    monkeypatch.setattr(
        sysconfig, "get_path", lambda name, *a: str(bin_) if name == "scripts" else real_path(name, *a)
    )
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")

    notes = tmp_path / "notes.jsonl"
    patch = tmp_path / "patch.toml"
    patch.write_text(
        f'[[plugin]]\nid = "model"\nuse = "models:model"\nconfig = {{ models = "{models}", state = '
        f'"{state / "claude"}" }}\n'
        f'[[plugin]]\nid = "ui"\nuse = "{__name__}:listing_ui"\n'
        f'config = {{ extension_seen = "{extension_seen}", models = "{models}", notes = "{notes}" }}\n'
    )

    result = CliRunner().invoke(main, ["--no-jail", "--patch", str(patch)])

    said = notes.read_text() if notes.exists() else ""
    assert result.exit_code == 0, result.output + said
    assert json.loads(cli_seen.read_text()) == {"key_given": True}, said
    extension = extension_seen.read_text()
    assert "PATH" in extension and _KEY not in extension and "HOLDING []" in extension
    transcripts = [p for p in state.rglob("*") if p.is_file() and "NAMES" in p.read_text(errors="replace")]
    assert any("transcript" in p.name for p in transcripts), sorted(str(p) for p in state.rglob("*"))
    for path in state.rglob("*"):
        if path.is_file():
            assert _DUMMY not in path.read_text(errors="replace"), path
    # the input's listing and the `!` command's: names only, neither with the key's
    listings = [json.loads(line)["text"] for line in said.splitlines() if "NAMES" in line]
    kept = "".join(p.read_text(errors="replace") for p in transcripts)
    assert "HOLDING []" in kept and _KEY not in kept
    (command,) = [text for text in listings if "the model reads this" in text]
    assert "'PATH'" in command and _KEY not in command and _LATE not in command
    assert _DUMMY not in said + result.output
