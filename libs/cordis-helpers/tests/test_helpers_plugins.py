"""What a `use` resolves to, and the composition cordis's loader makes of TOML layers with it."""

import importlib
import importlib.metadata
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from cordis import Key
from cordis.composition import Tree
from cordis.loader import boot
from cordis_helpers import PluginResolver, compose, parse_layer, resolve, scan

_WIRING = """
from cordis import Context, Key, component

GREETING = Key("greeting")


@component(provide=(GREETING,))
def greeter(ctx: Context, config: dict) -> None:
    ctx.set(GREETING, config.get("say", "hello"))
"""


@pytest.fixture
def plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A package on the path, its component in a submodule, as a `cordis.plugins` entry point."""
    name = "greeting_helpers_plugin"
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "wiring.py").write_text(_WIRING)
    monkeypatch.syspath_prepend(str(tmp_path))

    class Point:
        name = "hello"

        def load(self) -> object:
            return importlib.import_module("greeting_helpers_plugin")

    monkeypatch.setattr(importlib.metadata, "entry_points", lambda group: [Point()])
    yield name
    for module in [m for m in sys.modules if m.startswith(name)]:
        del sys.modules[module]


def test_a_plugins_component_is_found_in_any_of_its_modules(plugin: str) -> None:
    assert resolve("hello:greeter").name == "greeter"
    assert list(scan(importlib.import_module(plugin))) == ["greeter"]
    with pytest.raises(LookupError, match="this package has greeter"):
        resolve("hello:absent")


def test_a_component_is_found_by_module_and_attribute(plugin: str) -> None:
    assert resolve(f"{plugin}.wiring:greeter") is resolve("hello:greeter")
    with pytest.raises(LookupError, match="no attribute"):
        resolve(f"{plugin}.wiring:absent")
    with pytest.raises(TypeError, match="is not a component"):
        resolve(f"{plugin}.wiring:GREETING")
    with pytest.raises(ValueError, match="plugin:component"):
        resolve(f"{plugin}.wiring")


def test_an_unknown_module_says_which_plugins_are_installed(plugin: str) -> None:
    with pytest.raises(ModuleNotFoundError) as raised:
        resolve("no_such_plugin:thing")
    assert "installed plugins: hello" in "".join(raised.value.__notes__)


async def test_layers_boot_on_cordiss_loader(plugin: str) -> None:
    layer = parse_layer('[[plugin]]\nid = "g"\nuse = "hello:greeter"\nconfig = { say = "hi" }\n')
    booted = await boot(Tree(tuple(compose([layer])), frozendict()), resolver=PluginResolver())
    await booted.runtime.settle()
    greeting: Key[str] = booted.loader.keys["greeting"]
    assert booted.runtime.root.get(greeting) == "hi"
    await booted.runtime.shutdown()
