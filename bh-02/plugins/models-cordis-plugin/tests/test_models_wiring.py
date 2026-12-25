"""The rows driven by hand: the model row binds its named model's provider, entered, and starts
nothing; one it can't use still binds, saying why at each step; the catalog binds `models`."""

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, cast

import pytest

from bh_02_keys import LOADER, MODEL, MODELS
from cordis import Context, Fiber, Key, Runtime, component
from models_cordis_plugin import Catalog, ModelConfig, ModelsError, Unusable, catalog, model
from models_cordis_plugin.claude_code import ClaudeCodeError, ClaudeCodeModel
from models_cordis_plugin.openai import OpenAIModel


@pytest.fixture(autouse=True)
def _own_models_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


async def _bound(config: ModelConfig) -> tuple[Any, Runtime]:
    """What the row binds under `model`, on a runtime, and the runtime: shut it down to leave."""
    rt = Runtime()
    fiber = cast(Fiber, rt.root.use(model, {f.name: getattr(config, f.name) for f in fields(config)}))
    await rt.settle()
    assert fiber.outcome is None
    return rt.root.get(MODEL), rt


_SUB = {"sub": {"provider": "claude-code", "models": {"sonnet": {"id": "sonnet"}, "haiku": {"id": "haiku"}}}}


async def test_a_claude_code_model_binds_and_the_credential_is_read_at_the_first_step(
    tmp_path: Path,
) -> None:
    config = ModelConfig(default="sub/sonnet", extra=_SUB, state=str(tmp_path / "state"))
    bound, rt = await _bound(config)
    assert isinstance(bound, ClaudeCodeModel)  # an async context manager: left with the row
    with pytest.raises(ClaudeCodeError, match="the endpoint has no `key`"):
        async for _ in bound.complete([{"role": "user", "content": "hi"}], []):
            pass
    await rt.shutdown()


async def test_a_model_from_the_models_file_on_an_openai_endpoint(tmp_path: Path) -> None:
    models = tmp_path / "models.toml"
    models.write_text(
        '[local]\nprovider = "openai"\nbase_url = "http://127.0.0.1:9/v1"\nmodels.llama.id = "llama3.2"\n'
    )
    bound, rt = await _bound(ModelConfig(default="local/llama", models=str(models)))
    assert isinstance(bound, OpenAIModel)
    await rt.shutdown()


_M = {"m": {"id": "y"}}  # one model, `x/m`


@pytest.mark.parametrize(
    ("config", "said"),
    [
        (ModelConfig(), "no model is chosen: neither --model, /model nor the models file's `default`"),
        (ModelConfig(default="gpt-9"), "no model named 'gpt-9'"),
        (
            ModelConfig(default="x/m", extra={"x": {"models": _M}}),
            "endpoint 'x' (the model row's extra) names no provider",
        ),
        (
            ModelConfig(
                default="x/m", extra={"x": {"provider": "openai", "base_url": "localhost:1", "models": _M}}
            ),
            "base_url 'localhost:1' is not an http(s) URL",
        ),
        (
            ModelConfig(default="x/m", extra={"x": {"provider": "nope.module:thing", "models": _M}}),
            "names the provider 'nope.module:thing', which can't be loaded",
        ),
        (
            ModelConfig(default="x/m", extra={"x": {"provider": f"{__name__}:_failing", "models": _M}}),
            f"its provider '{__name__}:_failing' failed to make the model (TypeError: no id y)",
        ),
    ],
)
async def test_a_model_that_can_t_be_used_still_binds_and_each_step_says_why(
    config: ModelConfig, said: str
) -> None:
    bound, rt = await _bound(config)
    assert isinstance(bound, Unusable)
    for _ in range(2):  # every step, not only the first
        with pytest.raises(ModelsError) as raised:
            async for _ in bound.complete([{"role": "user", "content": "hi"}], []):
                pass
        assert said in raised.value.message
    await rt.shutdown()


async def test_a_factory_provider_is_given_the_model_s_table() -> None:
    endpoint = {"provider": f"{__name__}:_factory", "shared": 1, "models": {"f": {"id": "f1", "own": 2}}}
    bound, rt = await _bound(ModelConfig(default="fake/f", extra={"fake": endpoint}))
    assert bound == {"provider": f"{__name__}:_factory", "shared": 1, "id": "f1", "own": 2}
    await rt.shutdown()


def _factory(table: Any) -> Any:
    return dict(table)


def _failing(table: Any) -> Any:
    raise TypeError(f"no id {table['id']}")


@dataclass
class _Entry:
    id: str
    url: str | None
    config: dict[str, Any]


class _Loader:
    def entries(self) -> list[_Entry]:
        return [_Entry("model", "models:model", {"default": "sub/haiku", "extra": _SUB})]


async def test_the_catalog_row_binds_the_models_over_the_loader() -> None:
    loader: Key[Any] = LOADER

    @component(provide=(loader,))
    def host(ctx: Context, config: None) -> None:
        ctx.set(loader, _Loader())

    rt = Runtime()
    rt.root.use(host)
    fiber = cast(Fiber, rt.root.use(catalog))
    await rt.settle()
    assert fiber.outcome is None
    bound = rt.root.get(MODELS)
    assert isinstance(bound, Catalog) and bound.current() == {"name": "sub/haiku", "provider": "claude-code"}
    await rt.shutdown()
