"""`bh-02/CONTRACTS.md` says which components bind and read each key: held here to what the
components declare (`provide`, `inject`) and to the shipped layer.

Plugins are reached as a layer reaches them, by their entry points, so this imports none of them.
"""

import importlib.metadata
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

import bh_02_keys
from bh_02 import bootstrap, testing
from cordis import Component, Key
from cordis_helpers.plugins import scan

_ROOT = Path(__file__).resolve().parents[3]
_CONTRACTS = _ROOT / "bh-02" / "CONTRACTS.md"
_LAYER = _ROOT / "bh-02" / "app" / "src" / "bh_02" / "bh-02.toml"

_KEYS: dict[str, Key[Any]] = {key.name: key for key in (getattr(bh_02_keys, n) for n in bh_02_keys.__all__)}
# what the host publishes itself, by no component: CONTRACTS.md says "the shell"
_SHELL = "the shell"
_BY_THE_SHELL = ("lifecycle", "loader")
# the rows `bootstrap.run` adds to every composition
_BOOTSTRAP_ROWS = {rid: f"bh_02.bootstrap:{rid}" for rid in ("shell", "host", "session")}
# the one row whose id is not the key it binds: `done` is a signal, not what fills the role
_NAMED_FOR_ITS_ROLE = ("chat",)

_REF = re.compile(r"`([a-z_][a-z0-9_.-]*:(?:[a-z0-9_]+|\*))`")
_TEST = re.compile(r"`(test_[a-z0-9_]+\.py)::(test_[a-z0-9_]+)`")
_PARENTHESISED = re.compile(r"\([^()]*\)")


def _components() -> dict[str, Component[Any]]:
    """Every component a `use` can name in bh-02, by that name."""
    found: dict[str, Component[Any]] = {}
    for point in importlib.metadata.entry_points(group="cordis.plugins"):
        if (_ROOT / "bh-02" / "plugins" / f"{point.name}-cordis-plugin").is_dir():
            found.update({f"{point.name}:{name}": made for name, made in scan(point.load()).items()})
    for module in (bootstrap, testing):
        found.update({f"{module.__name__}:{name}": made for name, made in scan(module).items()})
    return found


def _table(text: str) -> dict[str, tuple[str, str]]:
    """The Keys table: each key to its `Bound by` and `Read by` cells."""
    section = text.split("\n## Keys\n", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        if line.startswith("| `"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
            rows[cells[0].strip("`")] = (cells[2], cells[3])
    return rows


def _named(cell: str) -> set[str]:
    """The components a cell names, and "the shell". What it says in parentheses is prose about
    them, and names none."""
    while (plainer := _PARENTHESISED.sub("", cell)) != cell:
        cell = plainer
    return set(_REF.findall(cell)) | ({_SHELL} if _SHELL in cell else set())


def _covered(named: set[str], declared: set[str]) -> set[str]:
    """`named`, a `module:*` among them replaced by the components of `module` in `declared`."""
    covered: set[str] = set()
    for name in named:
        if name.endswith(":*"):
            matches = {ref for ref in declared if ref.startswith(name[:-1])}
            covered |= matches or {name}
        else:
            covered.add(name)
    return covered


def _column_problems(text: str, components: Mapping[str, Component[Any]]) -> list[str]:
    """Where the table and the components' declarations disagree, a line each."""
    table = _table(text)
    problems = [f"`{key}` is a key of bh_02_keys with no row" for key in _KEYS.keys() - table.keys()]
    problems += [f"`{key}` has a row and is no key of bh_02_keys" for key in table.keys() - _KEYS.keys()]
    for name, key in _KEYS.items():
        if name not in table:
            continue
        for column, cell, attribute in zip(
            ("Bound by", "Read by"), table[name], ("provide", "inject"), strict=True
        ):
            declared = {
                ref for ref, made in components.items() if any(k is key for k in getattr(made, attribute))
            }
            if column == "Bound by" and name in _BY_THE_SHELL:
                declared.add(_SHELL)
            named = _covered(_named(cell), declared)
            problems += [
                f"`{name}`: {column} leaves out `{ref}`, whose {attribute}= names it"
                for ref in declared - named
            ]
            problems += [
                f"`{name}`: {column} names `{ref}`, whose {attribute}= does not name it"
                for ref in named - declared
            ]
    return sorted(problems)


def _shipped_rows() -> dict[str, str]:
    """Each row every composition starts from, by id, to its `use`."""
    layer = tomllib.loads(_LAYER.read_text(encoding="utf-8"))
    return {row["id"]: row["use"] for row in layer["plugin"]} | _BOOTSTRAP_ROWS


def _layer_problems(rows: Mapping[str, str], components: Mapping[str, Component[Any]]) -> list[str]:
    """Where the shipped rows disagree with what CONTRACTS.md says of them: each names a component,
    every key but the shell's is bound by one, and a row that binds one key has its name as id."""
    problems = [
        f"row `{rid}` uses `{use}`, which is no component"
        for rid, use in rows.items()
        if use not in components
    ]
    bound = {key.name for use in rows.values() if use in components for key in components[use].provide}
    problems += [f"`{key}` is bound by no shipped row" for key in _KEYS.keys() - bound - set(_BY_THE_SHELL)]
    for rid, use in rows.items():
        if use not in components:
            continue
        provided = [key.name for key in components[use].provide]
        if len(provided) == 1 and rid != provided[0] and rid not in _NAMED_FOR_ITS_ROLE:
            problems.append(f"row `{rid}` binds `{provided[0]}` alone, so its id is that key's name")
        if not provided and rid in _KEYS:
            problems.append(f"row `{rid}` has a key's name and binds nothing")
    return sorted(problems)


def _missing_tests(text: str) -> list[str]:
    """Each test the promises' table names that is not there to run."""
    named = set(_TEST.findall(text.split("\n## What proves each promise\n", 1)[1]))
    files = {path.name: path for top in ("bh-02", "libs") for path in (_ROOT / top).rglob("tests/test_*.py")}
    return sorted(
        f"{file}::{test}"
        for file, test in named
        if file not in files or f"def {test}(" not in files[file].read_text(encoding="utf-8")
    )


def test_every_test_named_for_a_promise_is_there() -> None:
    assert _missing_tests(_CONTRACTS.read_text(encoding="utf-8")) == []


def test_a_named_test_that_is_gone_is_found() -> None:
    text = "\n## What proves each promise\n`test_contracts_keys.py::test_that_was_never_written`"
    assert _missing_tests(text) == ["test_contracts_keys.py::test_that_was_never_written"]


@pytest.mark.parametrize(
    ("key", "injects"),
    [
        ("tools", ()),
        ("system", ()),
        ("executor", ()),
        ("carried", ()),
        ("access", ()),
        ("commands", ()),
        ("models", ("loader",)),
        ("approval", ("runner",)),
        ("jobs", ("output",)),
    ],
)
def test_a_row_said_to_depend_on_little_injects_no_more(key: str, injects: tuple[str, ...]) -> None:
    components = _components()
    binder = _shipped_rows()[key]
    assert sorted(k.name for k in components[binder].inject) == sorted(injects)


def test_the_bound_by_and_read_by_columns_are_what_the_components_declare() -> None:
    assert _column_problems(_CONTRACTS.read_text(encoding="utf-8"), _components()) == []


def test_the_shipped_rows_are_as_the_contracts_say() -> None:
    assert _layer_problems(_shipped_rows(), _components()) == []


@pytest.mark.parametrize(
    ("there", "planted", "said"),
    [
        ("| `commands:jobs` |", "| |", "`jobs`: Bound by leaves out `commands:jobs`"),
        (
            "| `commands:jobs` |",
            "| `commands:jobs`, `chat:converse` |",
            "`jobs`: Bound by names `chat:converse`",
        ),
        (
            "| `commands:registry` | `chat:converse`",
            "| `commands:registry` |",
            "`commands`: Read by leaves out `chat:converse`",
        ),
        ("| `session` |", "| `sitting` |", "`session` is a key of bh_02_keys with no row"),
    ],
)
def test_a_planted_drift_is_found(there: str, planted: str, said: str) -> None:
    text = _CONTRACTS.read_text(encoding="utf-8")
    assert there in text
    problems = _column_problems(text.replace(there, planted, 1), _components())
    assert any(problem.startswith(said) for problem in problems), problems


def test_a_planted_drift_in_the_layer_is_found() -> None:
    rows = dict(_shipped_rows())
    rows["chatter"] = rows.pop("jobs")
    del rows["transcript"]
    assert _layer_problems(rows, _components()) == [
        "`transcript` is bound by no shipped row",
        "row `chatter` binds `jobs` alone, so its id is that key's name",
    ]
