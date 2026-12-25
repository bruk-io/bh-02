"""The row brought up: it binds a factory, not a constructed (AppKit-backed) app."""

import pytest

# rumps installs only on darwin; the package imports it, so without it these tests skip by name.
pytest.importorskip("rumps")

from cordis import Runtime  # noqa: E402
from cordis.testing import drive  # noqa: E402
from cordis_helpers import providing  # noqa: E402
from warden_keys import PROCESSES, TRAY  # noqa: E402
from warden_systray_cordis_plugin import tray  # noqa: E402


class Processes:
    names: list[str] = []


async def test_the_row_binds_a_factory_and_runs_nothing() -> None:
    driven = await drive(tray, processes=Processes())
    assert driven.raised is None
    assert not driven.used

    runtime = Runtime()
    runtime.root.use(providing(PROCESSES, Processes()))
    runtime.root.use(tray)
    await runtime.settle()
    factory = runtime.root.get(TRAY)
    assert callable(factory)  # the factory; not called here, it would touch AppKit
    await runtime.shutdown()
