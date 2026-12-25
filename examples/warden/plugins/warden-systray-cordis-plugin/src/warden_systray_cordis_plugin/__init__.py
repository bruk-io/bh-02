"""A read-only macOS menu-bar listing of warden's managed processes."""

from warden_systray_cordis_plugin.tray import Snapshot, TrayApp, TrayConfig, menu_labels
from warden_systray_cordis_plugin.wiring import TRAY, tray

__all__ = ["TRAY", "Snapshot", "TrayApp", "TrayConfig", "menu_labels", "tray"]
