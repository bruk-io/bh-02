"""The component a `use` names: what `cordis.loader` asks its host for.

`plugin:component` is a component of an installed plugin, found through the `cordis.plugins`
entry point its package declares; `module:attribute` is any component by where it is. An entry
point is read from installed metadata, so a name added to a pyproject is not seen until the
distribution is reinstalled.
"""

import importlib
import importlib.metadata
import pkgutil
from collections.abc import Mapping
from types import ModuleType
from typing import Any

from cordis import Component

__all__ = ["PluginResolver", "resolve", "scan"]

_ENTRY_POINT_GROUP = "cordis.plugins"


def scan(package: ModuleType) -> dict[str, Component[Any]]:
    """The components defined in a module, or in a package and every module beneath it, by name.
    A module assembled at runtime must be in `sys.modules` under its own name, as the module of
    its components' functions."""
    modules = [package]
    for found in pkgutil.walk_packages(getattr(package, "__path__", []), f"{package.__name__}."):
        modules.append(importlib.import_module(found.name))
    return {
        value.name: value
        for module in modules
        for value in vars(module).values()
        if isinstance(value, Component) and getattr(value.apply, "__module__", None) == module.__name__
    }


def resolve(use: str) -> Component[Any]:
    """The component `use` names.

    Raises:
        ValueError: `use` is neither `plugin:component` nor `module:attribute`.
        LookupError: the plugin or module has no component of that name.
        TypeError: the module's attribute is not a component.
        ImportError: there is no such module; the error's notes name the installed plugins.
    """
    left, sep, right = use.partition(":")
    if not sep:
        raise ValueError(f"{use!r} must be 'plugin:component' or 'module:attribute'")
    plugins = {ep.name: ep for ep in importlib.metadata.entry_points(group=_ENTRY_POINT_GROUP)}
    if (ep := plugins.get(left)) is not None:
        found = scan(ep.load())
        if right in found:
            return found[right]
        known = ", ".join(sorted(found)) or "nothing"
        raise LookupError(f"no component named {right!r}; this package has {known}")
    try:
        module = importlib.import_module(left)
    except ImportError as e:
        e.add_note(f"no {left!r} plugin either; installed plugins: {_listed(plugins)}")
        raise
    if (obj := getattr(module, right, None)) is None:
        raise LookupError(f"{left} has no attribute {right!r}, and no {left!r} plugin is installed")
    if not isinstance(obj, Component):
        raise TypeError(f"{use} is not a component: decorate it with @component(...)")
    return obj


class PluginResolver:
    """`cordis.loader.Resolver` over `resolve`. It tracks no imports, which only cordis's hot
    module replacement reads."""

    def load(self, url: str) -> Component[Any]:
        return resolve(url)

    def imports(self, url: str) -> frozenset[str]:
        return frozenset()


def _listed(plugins: Mapping[str, object]) -> str:
    return ", ".join(sorted(plugins)) or "none"
