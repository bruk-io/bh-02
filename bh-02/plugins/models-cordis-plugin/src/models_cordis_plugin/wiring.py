"""The rows: the model itself, bound under `model`; the models there are, under `models`; and
`/model`, which lists them and switches by name."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import COMMANDS, JOBS, LOADER, MODEL, MODELS
from cordis import Context, Inverse, component
from cordis_helpers import Row, configured, format_layer, read_layer, require
from models_cordis_plugin.catalog import Catalog, Entries
from models_cordis_plugin.named import ModelConfig
from models_cordis_plugin.providers import opened
from models_cordis_plugin.switch import Models, Queue, Reloads, Switch, SwitchConfig

__all__ = ["CatalogConfig", "catalog", "model", "set_model", "shadowing", "switch"]


@runtime_checkable
class _Registrar(Protocol):
    """What `/model` needs of the `commands` value: a registration and its remover."""

    def register(
        self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[Any]]
    ) -> Callable[[], None]: ...


@component(provide=(MODEL,))
async def model(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills a `model` row: `use = "models:model"`. The model `config.default` names, on its
    provider, entered for as long as the row is up (`/model` changes `default`, which reloads
    this row alone and whatever depends on `model`).

    Nothing starts until the first step (Claude Code needs the request's system prompt and
    tools; a key is read per request), so a composition without a credential comes up, and
    each step says what is missing. A model that can't be used (an unknown name, a table
    with a problem) binds too, and each step says what is wrong with it.
    """
    manager = opened(configured(config, ModelConfig, "model"))
    value = await manager.__aenter__()

    async def leave() -> None:
        await manager.__aexit__(None, None, None)

    yield leave
    ctx.set(MODEL, value)


@dataclass(frozen=True, slots=True)
class CatalogConfig:
    """`model_row`: the row whose config names the model (`model`)."""

    model_row: str = "model"


@component(inject=(LOADER,), provide=(MODELS,))
def catalog(ctx: Context, config: object) -> None:
    """Fills a `models` row: `use = "models:catalog"`. The models there are and which one the
    model row names, read fresh from the layers and the models file each time; it depends on
    the loader, which a `/model` does not replace, so a switch never reloads it, nor `/model` itself,
    nor the status bar."""
    settings = configured(config, CatalogConfig, "models")
    found: Any = ctx[LOADER]
    loader: Entries = require(found, Entries, "models: loader")
    ctx.set(MODELS, Catalog(loader, settings.model_row))


@component(inject=(COMMANDS, LOADER, MODELS, JOBS))
def switch(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `switch` row: `use = "models:switch"`. `/model` lists the models (`models`), the
    current one marked, and `/model NAME` names NAME as the model row's `default` in the
    session's layer (`layer`, on the row `model_row`) and reloads the layers. The reload is
    queued in `jobs`, run after the command has answered, and one that fails is told to the
    person there. It depends on `models`, not `model`, so a switch never reloads it."""
    settings = configured(config, SwitchConfig, "switch")
    commands: _Registrar = require(ctx[COMMANDS], _Registrar, "switch: commands")
    found: Any = ctx[LOADER]
    loader: Reloads = require(found, Reloads, "switch: loader")
    models: Models = require(ctx[MODELS], Models, "switch: models")
    jobs: Queue = require(ctx[JOBS], Queue, "switch: jobs")
    files = [str(path) for path in loader.layers]
    chosen = Switch(
        loader, models, settings, jobs, set_model, lambda layer, rid: shadowing(files, layer, rid)
    )
    yield commands.register(chosen.spec(), chosen.run)


def set_model(layer: str, rid: str, model: str) -> None:
    """Name `model` as row `rid`'s `default` in the layer file `layer`, keeping the rest of its
    config (the model row's `default` is the model's name)."""
    rows = read_layer(layer)
    current = next((r for r in rows if r.id == rid), Row(rid))
    kept = [r for r in rows if r.id != rid]
    chosen = Row(rid, current.use, {**(current.config or {}), "default": model}, current.disabled)
    Path(layer).write_text(format_layer([*kept, chosen], "This session's own layer; /model edits it."))


def shadowing(files: Sequence[str], layer: str, rid: str) -> str | None:
    """The first of the layer `files` composed after `layer` that sets row `rid`'s config, which
    replaces the config `layer` gives it whole (a `--patch` naming the model row, over the
    session's layer that /model edits); None when none does. A file that can't be read is
    skipped: the loader reports it."""
    mine = Path(layer).resolve()
    at = next((n for n, path in enumerate(files) if Path(path).resolve() == mine), None)
    for path in files[at + 1 :] if at is not None else []:
        try:
            rows = read_layer(path)
        except OSError, ValueError:
            continue
        if any(row.id == rid and row.config is not None for row in rows):
            return path
    return None
