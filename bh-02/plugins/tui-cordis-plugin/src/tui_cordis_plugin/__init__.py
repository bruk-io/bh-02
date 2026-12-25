"""A Textual app as the ui: `input`, `output` (whose `confirm` asks in a modal) and `frame`,
and rows that push status into the app's frame.

`app` is the Textual app and `running`; `ports` the values the ui binds (input, output,
frame); `wiring` the rows.
"""

from tui_cordis_plugin.app import BhApp, running
from tui_cordis_plugin.history import History, Replay, replayable
from tui_cordis_plugin.ports import AppCrashed, Bridge, Frame, TuiInput, TuiOutput
from tui_cordis_plugin.status import (
    Changes,
    CommandSink,
    CommandSource,
    Confinement,
    Entries,
    GradesField,
    ModelField,
    ModelSource,
    Running,
    Started,
    Starts,
    StatusConfig,
    StatusSink,
    TuiConfig,
)
from tui_cordis_plugin.wiring import grades, palette, status, ui

__all__ = [
    "AppCrashed",
    "BhApp",
    "Bridge",
    "Changes",
    "Frame",
    "CommandSink",
    "CommandSource",
    "Confinement",
    "Entries",
    "GradesField",
    "ModelField",
    "ModelSource",
    "Running",
    "Started",
    "Starts",
    "History",
    "Replay",
    "StatusConfig",
    "StatusSink",
    "TuiConfig",
    "TuiInput",
    "TuiOutput",
    "grades",
    "palette",
    "replayable",
    "running",
    "status",
    "ui",
]
