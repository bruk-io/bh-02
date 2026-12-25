"""`bh-02 graph`: the composition as text, from the layers and the components' declarations, with no
row started."""

import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from bh_02 import bootstrap
from bh_02.cli import main
from cordis import Component, Context, Key, component
from cordis.composition import Entry

_A = Key[object]("a")
_B = Key[object]("b")
_C = Key[object]("c")
_HOSTED = Key[object]("hosted")


@component(inject=(_HOSTED,), provide=(_A,))
def first(ctx: Context, config: object) -> None:
    raise AssertionError("graph started a row")


@component(inject=(_A,), provide=(_B,))
def second(ctx: Context, config: object) -> None:
    raise AssertionError("graph started a row")


@component(inject=(_B, _A))
def third(ctx: Context, config: object) -> None:
    raise AssertionError("graph started a row")


@component(inject=(_C,))
def starved(ctx: Context, config: object) -> None:
    raise AssertionError("graph started a row")


_COMPONENTS: dict[str, Component[object]] = {
    "first": first,
    "second": second,
    "third": third,
    "starved": starved,
}


def _rendered(*entries: Entry) -> list[str]:
    return bootstrap.graphed(entries, _COMPONENTS.__getitem__, (_HOSTED,))


def _entry(rid: str, use: str, *, disabled: bool = False) -> Entry:
    return Entry(rid, use, config={}, disabled=disabled)


def test_each_row_says_what_it_provides_injects_and_reloads() -> None:
    lines = _rendered(_entry("one", "first"), _entry("two", "second"), _entry("three", "third"))
    assert "\n".join(lines) == "\n".join(
        [
            "one  first",
            "  provides: a",
            "  injects:  hosted (from the shell)",
            "  restarting it also reloads: two, three",
            "two  second",
            "  provides: b",
            "  injects:  a (from one)",
            "  restarting it also reloads: three",
            "three  third",
            "  provides: -",
            "  injects:  a (from one), b (from two)",
            "  restarting it also reloads: -",
        ]
    )


def test_a_disabled_row_provides_nothing() -> None:
    lines = _rendered(_entry("one", "first", disabled=True), _entry("two", "second"))
    assert lines[:2] == ["one  first  (disabled)", "two  second"]
    assert "  injects:  a (no row provides it)" in lines
    assert lines[-1] == "two needs a; no row that can start provides it"


def test_a_key_nothing_provides_is_said() -> None:
    lines = _rendered(_entry("four", "starved"))
    assert "  injects:  c (no row provides it)" in lines
    assert lines[-1] == "four needs c; no row that can start provides it"


def test_a_key_two_rows_provide_is_said() -> None:
    lines = _rendered(_entry("one", "first"), _entry("other", "first"))
    assert lines[-1] == "`a` is provided by one and other; only one of them can start"


def test_a_use_that_names_nothing_is_a_line_and_the_rest_is_printed() -> None:
    lines = bootstrap.graphed([_entry("gone", "no_such_module:x"), _entry("two", "bh_02.bootstrap:session")])
    assert lines[0] == "gone  no_such_module:x"
    assert lines[1].startswith("  unresolved: ModuleNotFoundError:")
    assert "two  bh_02.bootstrap:session" in lines
    assert "  provides: session" in lines


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return tmp_path / "state"


def _shipped() -> dict[str, str]:
    layer = tomllib.loads(bootstrap.layers()[0].read_text(encoding="utf-8"))
    return {row["id"]: row["use"] for row in layer["plugin"]}


def test_graph_prints_every_shipped_row_and_the_shells(state: Path) -> None:
    result = CliRunner().invoke(main, ["graph"])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    for rid, use in _shipped().items():
        assert f"{rid}  {use}" in lines
    for rid in ("shell", "host", "session"):
        assert f"{rid}  bh_02.bootstrap:{rid}" in lines
    assert "no row provides it" not in result.stdout
    assert "unresolved" not in result.stdout
    assert not state.exists()  # no session made


def test_graph_shows_the_no_jail_runner_and_a_patch_and_starts_no_row(state: Path, tmp_path: Path) -> None:
    patch = tmp_path / "mine.toml"
    patch.write_text(
        f'[[plugin]]\nid = "boom"\nuse = "{__name__}:third"\n\n[[plugin]]\nid = "memory"\ndisabled = true\n'
    )
    result = CliRunner().invoke(main, ["--no-jail", "--patch", str(patch), "graph"])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert "runner  runner:unconfined" in lines
    assert f"boom  {__name__}:third" in lines
    assert "memory  memory:files  (disabled)" in lines


@pytest.mark.parametrize(
    ("text", "said"),
    [("[[plugin]\n", "fix the file or drop it"), ('[[plugin]]\nid = "new"\n', "has no `use`")],
)
def test_graph_refuses_a_layer_a_launch_would_refuse(
    state: Path, tmp_path: Path, text: str, said: str
) -> None:
    patch = tmp_path / "bad.toml"
    patch.write_text(text)
    result = CliRunner().invoke(main, ["--patch", str(patch), "graph"])
    assert result.exit_code == 1
    assert said in result.stderr


def test_graph_refuses_resume(state: Path) -> None:
    result = CliRunner().invoke(main, ["--resume", "x", "graph"])
    assert result.exit_code == 2
    assert "session.toml" in result.stderr
