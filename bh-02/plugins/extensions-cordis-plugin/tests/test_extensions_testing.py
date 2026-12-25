"""`PlainJail`, the runner mechanism these tests use, against real processes."""

import os
import sys
from pathlib import Path

from extensions_cordis_plugin.testing import PlainJail

_ACCEPTS_AND_EXITS = """
import socket, sys
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(sys.argv[1])
server.listen()
server.accept()
"""


async def test_stop_takes_a_group_that_holds_only_an_unreaped_zombie(tmp_path: Path) -> None:
    # darwin answers killpg on such a group with EPERM, not ESRCH.
    started = await PlainJail().start(
        lambda endpoint: [sys.executable, "-c", _ACCEPTS_AND_EXITS, endpoint], cwd=str(tmp_path)
    )
    # Blocks the event loop on purpose until the program has exited, and leaves it unreaped:
    # asyncio reaps on the loop, which doesn't run again until stop() has signalled the group.
    os.waitid(os.P_PID, started.process.pid, os.WEXITED | os.WNOWAIT)
    assert started.process.returncode is None

    await started.stop()

    assert started.process.returncode == 0
    assert not Path(started.endpoint).parent.exists()
