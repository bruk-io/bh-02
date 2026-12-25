"""The worker on the oldest Python it runs on, 3.12: a project's `.venv` may be on it, and the rest
of bh-02 is on a newer one, so nothing else here would notice `worker.py` using what 3.12 lacks."""

import asyncio
import json
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from python_cordis_plugin import worker_argv
from runner_cordis_plugin import Unjailed

_ECHO = {
    "name": "echo",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
}


def _oldest_python() -> str:
    """A Python 3.12, as uv finds one. None is a failure, never a skip: a skip would pass with the
    floor untested."""
    found = subprocess.run(
        ["uv", "python", "find", "--no-project", "3.12"], capture_output=True, text=True, check=False
    )
    if found.returncode != 0:
        pytest.fail(
            f"no Python 3.12 to run the worker on; `uv python install 3.12` gets one ({found.stderr.strip()})"
        )
    return found.stdout.strip()


async def test_the_worker_runs_inputs_a_tool_call_and_an_interrupt_on_python_3_12(tmp_path: Path) -> None:
    python = _oldest_python()

    def argv(endpoint: str) -> list[str]:
        _, *rest = worker_argv(endpoint)
        return [python, *rest]

    running = Path(tempfile.mkdtemp(dir=tmp_path), "running")
    started = await Unjailed().start(argv, cwd=str(tmp_path))
    try:
        reader, writer = await asyncio.open_unix_connection(sock=started.connection, limit=1 << 20)

        def send(message: Mapping[str, Any]) -> None:
            writer.write(json.dumps(message).encode() + b"\n")

        async def read() -> dict[str, Any]:
            return json.loads(await reader.readline())

        def run(code: str) -> None:
            send({"op": "exec", "code": code, "tools": [_ECHO]})

        async with asyncio.timeout(60):
            send({"op": "hello"})

            run("import sys\nsys.version_info[:2]")
            done = await read()
            assert (done["output"], done["error"]) == ("(3, 12)\n", None), done

            run("said = tools.echo(text='hi')\nsaid.upper()")
            call = await read()
            assert (call["op"], call["name"], call["input"]) == ("call", "echo", {"text": "hi"}), call
            send({"op": "answer", "id": call["id"], "content": "hi back", "failed": False})
            done = await read()
            assert (done["output"], done["error"]) == ("'HI BACK'\n", None), done

            run(f"import time\nopen({str(running)!r}, 'w').close()\ntime.sleep(50)")
            while not running.exists():
                await asyncio.sleep(0.01)
            assert started.interrupt()
            done = await read()
            assert str(done["error"]).startswith("KeyboardInterrupt"), done

            run("said")
            done = await read()
            assert (done["output"], done["error"]) == ("'hi back'\n", None), done
        writer.close()
    finally:
        await started.stop()
