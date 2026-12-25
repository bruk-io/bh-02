"""A key an openai endpoint's `key` prints, with a `cmd` or an `op`: a helper (a company's token
tool, a password manager), the same way Claude Code's `apiKeyHelper` gets one.

The command (`KeySpec.command`: the `cmd`, or `op read <reference>`) runs as the person, through
their shell, with bh-02's environment and no input, when a request needs a key; what it prints on
stdout, trimmed, is the key. It is never held anywhere but the request headers it goes into (the
openai provider keeps those for the key's `ttl_ms`, as Claude Code keeps its helper's key), and an
error about it names the command, never what it printed. Only the models file may name one (`named`:
never a layer's `extra`), as only it may name a factory.

The command runs in a session of its own, so it has no controlling terminal: bh-02's is the app's,
and a command that opens `/dev/tty` is refused there rather than reading the person's typing,
changing the terminal's modes, or being stopped for it (a stopped child also blocks the event loop on
macOS, past every deadline). So one that must ask the person something at a terminal gives no key.

A command whose key is not waited for any more (past its deadline, a reply stopped, the row
leaving) is killed with what it started. Its shell leads the session's one process group and ends
that whole group when it is terminated; so a program the command left running after it had itself
ended is not reached.
"""

import asyncio
import contextlib
from typing import Final

from models_cordis_plugin.named import ModelsError

__all__ = ["command_key"]

_DEADLINE: Final = 60.0  # seconds: a first `npx` run downloads its package
_REAP: Final = 1.0  # seconds to wait for a killed command to be gone
# The command (`$1`) runs beside this shell, which waits for it and, told to end, kills its own
# process group: itself, the command, and whatever the command started.
_UNDER: Final = """trap 'kill -KILL 0' TERM
eval "$1" &
wait $!"""


async def command_key(name: str, command: str, *, deadline: float = _DEADLINE) -> str:
    """The key `command` prints for `name` (an endpoint or a model of one, as the person wrote it).

    Raises:
        ModelsError: the command can't be started, runs past `deadline`, fails, or prints nothing.
    """
    starting = asyncio.ensure_future(
        asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            _UNDER,
            "sh",
            command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,  # no controlling terminal, and a process group of its own
        )
    )
    try:
        process = await asyncio.shield(starting)
    except asyncio.CancelledError:
        # cancelled before the start returned, when the command may already run: cancelling the
        # start itself would kill the shell alone, past its trap, and leave what it has started
        ending = asyncio.ensure_future(_end_once_started(starting))
        while not ending.done():  # cancelled again: the start and the ending still run to their end
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({ending})
        ending.result()
        raise
    except OSError as error:
        raise ModelsError(
            "authentication_failed", _failed(name, command, f"can't start ({error.strerror})")
        ) from None
    heard = False  # the command ended and everything it printed was read
    try:
        async with asyncio.timeout(deadline):
            printed, _ = await process.communicate()
        heard = True
    except TimeoutError:
        raise ModelsError(
            "authentication_failed", _failed(name, command, f"printed no key within {deadline:g} s")
        ) from None
    finally:
        if not heard:
            await _end(process)
    if process.returncode != 0:
        raise ModelsError(
            "authentication_failed", _failed(name, command, f"exited with {process.returncode}")
        )
    if not printed.strip():
        raise ModelsError("authentication_failed", _failed(name, command, "printed nothing"))
    return printed.decode("utf-8", errors="replace").strip()


async def _end_once_started(starting: asyncio.Future[asyncio.subprocess.Process]) -> None:
    """End the command `starting` starts, once it has; one that can't start needs no ending."""
    with contextlib.suppress(OSError):
        await _end(await starting)


async def _end(process: asyncio.subprocess.Process) -> None:
    """Tell the command's shell to end its process group (`_UNDER`), and wait a moment for it."""
    with contextlib.suppress(ProcessLookupError):  # already gone
        process.terminate()
    # a program out of its reach can hold its output open, which `wait` waits for
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_REAP):
            await process.wait()


def _failed(name: str, command: str, what: str) -> str:
    """What the person is told when `name`'s key command gives no key (`what` happened), never
    anything it printed."""
    return (
        f"{name!r}'s key command `{command}` {what}, so the request has no key. Run it in a terminal to "
        "see why, fix its `key` in the models file, then send the message again."
    )
