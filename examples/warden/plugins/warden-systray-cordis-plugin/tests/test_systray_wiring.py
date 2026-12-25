"""The row brought up: it binds a factory, not a constructed (AppKit-backed) app."""

from collections.abc import Callable

import pytest

# rumps installs only on darwin; the package imports it, so without it these tests skip by name.
pytest.importorskip("rumps")

from cordis import Runtime  # noqa: E402
from cordis.testing import drive  # noqa: E402
from cordis_helpers import providing  # noqa: E402
from warden_keys import PROCESSES, TRAY  # noqa: E402
from warden_systray_cordis_plugin import tray, wiring  # noqa: E402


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


async def test_the_app_reads_the_registry_bound_now_not_at_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app outlives its row's episodes, so it must not keep the registry it started with."""
    handed: list[Callable[[], object]] = []
    # AppKit's app is stood in for; what it is handed is the row's own.
    monkeypatch.setattr(wiring, "TrayApp", lambda processes, config: handed.append(processes))
    runtime = Runtime()
    first, second = Processes(), Processes()
    provider = runtime.root.use(providing(PROCESSES, first))
    runtime.root.use(tray)
    await runtime.settle()
    factory = runtime.root.get(TRAY)
    assert factory is not None
    factory()
    assert handed[0]() is first

    provider.retire()
    await runtime.settle()
    assert handed[0]() is None
    runtime.remove(provider)
    runtime.root.use(providing(PROCESSES, second))
    await runtime.settle()

    assert handed[0]() is second
    await runtime.shutdown()
