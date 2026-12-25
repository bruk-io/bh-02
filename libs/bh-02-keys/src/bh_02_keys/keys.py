"""The keys bh-02's plugins wire themselves by, one object per name.

A cordis `Key` compares by name, but each object draws a realm of its own: a provider and a
consumer link only when they hold the same object, and `cordis.loader` refuses two objects of
one name. No plugin imports another, so the objects live here. What is bound under each, and
what it promises, is `bh-02/CONTRACTS.md`; each consumer declares the shape it needs as a
Protocol of its own, which is why every key is `Key[Any]`.

The `commutative` ones are brokers: one row binds the key and each contributor registers an
entry of its own, in any order.
"""

from typing import Any

from cordis import Key

__all__ = [
    "ACCESS",
    "APPROVAL",
    "ASIDES",
    "ASKER",
    "CARRIED",
    "COMMANDS",
    "DONE",
    "EXECUTOR",
    "FRAME",
    "HELD_NAMES",
    "HOST",
    "INPUT",
    "JOBS",
    "LIFECYCLE",
    "LOADER",
    "LOOP",
    "MEMORY",
    "MODEL",
    "MODELS",
    "OUTPUT",
    "PREFACES",
    "RECALL_CHOOSER",
    "ROSTER",
    "RUNNER",
    "SESSION",
    "SYSTEM",
    "TOOLS",
    "TRANSCRIPT",
]

HOST: Key[Any] = Key("host")
HELD_NAMES: Key[Any] = Key("held-names")
SESSION: Key[Any] = Key("session")
LOADER: Key[Any] = Key("loader")
LIFECYCLE: Key[Any] = Key("lifecycle")
LOOP: Key[Any] = Key("loop")
MODEL: Key[Any] = Key("model")
MODELS: Key[Any] = Key("models")
TRANSCRIPT: Key[Any] = Key("transcript")
EXECUTOR: Key[Any] = Key("executor")
APPROVAL: Key[Any] = Key("approval")
RUNNER: Key[Any] = Key("runner")
INPUT: Key[Any] = Key("input")
OUTPUT: Key[Any] = Key("output")
DONE: Key[Any] = Key("done")
JOBS: Key[Any] = Key("jobs")
MEMORY: Key[Any] = Key("memory")
RECALL_CHOOSER: Key[Any] = Key("recall-chooser")
ASKER: Key[Any] = Key("asker")
ROSTER: Key[Any] = Key("roster")

TOOLS: Key[Any] = Key("tools", commutative=True)
SYSTEM: Key[Any] = Key("system", commutative=True)
ASIDES: Key[Any] = Key("asides", commutative=True)
PREFACES: Key[Any] = Key("prefaces", commutative=True)
CARRIED: Key[Any] = Key("carried", commutative=True)
ACCESS: Key[Any] = Key("access", commutative=True)
COMMANDS: Key[Any] = Key("commands", commutative=True)
FRAME: Key[Any] = Key("frame", commutative=True)
