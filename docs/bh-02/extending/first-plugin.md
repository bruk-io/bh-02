# Build your first bh-02 plugin

You will add a `/hello` command to bh-02: four files, a test, and one layer that switches it on.
You need a checkout of the repository with `uv sync --all-packages` done. Run every command from
its root. What each step leaves out is in [Writing a plugin](plugins.md).

Three words first. A **component** is a function that adds one thing to the running program. A
**row** is a component a **layer** (a TOML file) has asked bh-02 to run. A **key** is the name a
row finds another row's value by. The [Glossary](../reference/glossary.md) has the rest.

## 1. Make the package

```text
bh-02/plugins/hello-cordis-plugin/
├── pyproject.toml
├── src/hello_cordis_plugin/
│   ├── __init__.py
│   ├── py.typed          (empty)
│   └── wiring.py
└── tests/
    └── test_hello_wiring.py
```

`pyproject.toml`. The entry point is the name a layer will use:

```toml title="pyproject.toml"
[project]
name = "hello-cordis-plugin"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = ["bh-02-keys", "cordis", "cordis-helpers"]

[project.entry-points."cordis.plugins"]
hello = "hello_cordis_plugin"

[tool.uv.sources]
bh-02-keys = { workspace = true }
cordis = { workspace = true }
cordis-helpers = { workspace = true }

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/hello_cordis_plugin"]
```

## 2. Write the component

```python title="src/hello_cordis_plugin/wiring.py"
"""The `/hello` command."""

from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import COMMANDS
from cordis import Context, Inverse, component
from cordis_helpers import require

__all__ = ["hello"]


@runtime_checkable
class _Commands(Protocol):
    def register(
        self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[str]]
    ) -> Callable[[], None]: ...


async def _greet(args: str) -> str:
    return f"hello, {args or 'there'}"


@component(inject=(COMMANDS,))
def hello(ctx: Context, config: object) -> Iterator[Inverse]:
    """Add `/hello` to the commands for as long as this row runs."""
    commands = require(ctx[COMMANDS], _Commands, "hello: commands")
    spec = {"name": "hello", "help": "Say hello", "usage": "/hello [NAME]"}
    yield commands.register(spec, _greet)
```

And what the package offers:

```python title="src/hello_cordis_plugin/__init__.py"
"""A `/hello` command for bh-02."""

from hello_cordis_plugin.wiring import hello

__all__ = ["hello"]
```

Read it from the decorator down:

- `inject=(COMMANDS,)` says the row needs the value under the `commands` key. bh-02 starts it
  once that value is there.
- `_Commands` is what **you** need of that value, and no more. No plugin imports another, so you
  write it yourself; [Contracts](../reference/contracts.md) says what is really bound there.
  `require` fails the row with a message if the value does not fit.
- `register` returns a function that removes the command. `yield` hands it to cordis, which calls
  it when the row goes. That is all the cleanup there is.

## 3. Test it

`drive` runs a component without starting bh-02: you give it the values it needs, and it can undo
what the component did.

```python title="tests/test_hello_wiring.py"
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from cordis.testing import drive
from hello_cordis_plugin import hello


class _Commands:
    def __init__(self) -> None:
        self.runs: dict[str, Callable[[str], Awaitable[str]]] = {}

    def register(self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[str]]) -> Callable[[], None]:
        self.runs[spec["name"]] = run
        return lambda: self.runs.clear()


async def test_hello_greets_and_leaves_with_its_row() -> None:
    commands = _Commands()
    driven = await drive(hello, commands=commands)

    assert await commands.runs["hello"]("Ada") == "hello, Ada"
    await driven.revert()
    assert commands.runs == {}
```

```sh
uv sync --all-packages
uv run pytest bh-02/plugins/hello-cordis-plugin -q
```

The sync matters: bh-02 finds a plugin by what is installed, not by what is on disk.

## 4. Switch it on

A layer of your own adds one row. `use` is `plugin:component`:

```toml title="hello.toml"
[[plugin]]
id = "hello"
use = "hello:hello"
```

```sh
uv run bh-02 --patch hello.toml            # on a Mac: add --no-jail
```

Type `/hello Ada`. bh-02 watches its layers, so you can add `disabled = true` to the row while it
runs, and the command goes.

## Where to go next

Before you commit it, run `scripts/check bh-02/plugins/hello-cordis-plugin`. It also adds your
package to the architecture gate's list in the root `pyproject.toml`; commit that change too.

- [Writing a plugin](plugins.md): replacing a shipped part, and fake models to try it without a
  login.
- [Contracts](../reference/contracts.md): every key, its shape, and who binds and reads it.
- [Rows and layers](../how-it-works/rows-and-layers.md): what reloads when a row changes.
- [The shipped plugins](../reference/plugins/commands.md): each one's README is an example.
