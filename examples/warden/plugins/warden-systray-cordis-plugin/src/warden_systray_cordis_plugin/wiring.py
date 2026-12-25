"""The row: a tray-app factory bound under `tray`, built (but not run) when it activates."""

from cordis import Context, component
from cordis_helpers import configured, require
from warden_keys import PROCESSES, TRAY
from warden_systray_cordis_plugin.tray import Snapshot, TrayApp, TrayConfig

__all__ = ["TRAY", "tray"]


@component(inject=(PROCESSES,), provide=(TRAY,))
def tray(ctx: Context, config: object) -> None:
    """Fills the `tray` row: `use = "warden-systray:tray"`.

    Binds a zero-argument factory, not a constructed `TrayApp`: this component runs on
    whichever thread's event loop the runtime is on, but `TrayApp` wraps AppKit state that
    belongs to the main thread. The shell, the one thing that owns the main thread, calls
    the factory there, then `.run()`.
    """
    settings = configured(config, TrayConfig, "warden-systray:tray")
    processes = require(ctx[PROCESSES], Snapshot, "warden-systray:tray: processes")
    ctx.set(TRAY, lambda: TrayApp(processes, settings))
