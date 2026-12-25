"""The keys warden's plugins and shell wire themselves by, one object per name.

A cordis `Key` compares by name, but each object draws a realm of its own, so what a row and
its consumer agree on is the object. No plugin imports another, so the objects live here. What
is bound under each is `examples/warden/CONTRACTS.md`; each consumer declares the shape it
needs as a Protocol of its own.
"""

from typing import Any

from cordis import Key

__all__ = ["PROCESSES", "TRAY"]

PROCESSES: Key[Any] = Key("processes")  # the registry every managed process registers into
TRAY: Key[Any] = Key("tray")  # the tray app's factory, which the shell calls on the main thread
