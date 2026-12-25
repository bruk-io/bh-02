"""`docs/bh-02/extending/first-plugin.md`'s code, written out as its reader would and run."""

import asyncio
import re
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from bh_02.bootstrap import booted
from bh_02_keys import COMMANDS
from cordis_helpers.plugins import scan

_PAGE = Path(__file__).resolve().parents[3] / "docs" / "bh-02" / "extending" / "first-plugin.md"
_TITLED = re.compile(r'^```[a-z]+ title="([^"]+)"\n(.*?)^```$', re.MULTILINE | re.DOTALL)
_PACKAGE = "hello_cordis_plugin"


def _files() -> dict[str, str]:
    """Each file the page has its reader write, by the path its block is titled with."""
    return dict(_TITLED.findall(_PAGE.read_text(encoding="utf-8")))


@pytest.fixture
def written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The page's files, on disk and importable; forgotten afterwards."""
    for name, text in _files().items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "src"))
    yield tmp_path
    for module in [name for name in sys.modules if name.partition(".")[0] == _PACKAGE]:
        del sys.modules[module]


def test_the_page_has_every_file_it_tells_its_reader_to_write() -> None:
    assert sorted(_files()) == [
        "hello.toml",
        "pyproject.toml",
        f"src/{_PACKAGE}/__init__.py",
        f"src/{_PACKAGE}/wiring.py",
        "tests/test_hello_wiring.py",
    ]


def test_the_entry_point_and_the_layer_name_the_component(written: Path) -> None:
    project = tomllib.loads((written / "pyproject.toml").read_text(encoding="utf-8"))
    (row,) = tomllib.loads((written / "hello.toml").read_text(encoding="utf-8"))["plugin"]
    ((plugin, package),) = project["project"]["entry-points"]["cordis.plugins"].items()
    module = __import__(package)
    assert row["use"].split(":")[0] == plugin
    assert row["use"].split(":")[1] in scan(module)


def test_the_page_s_own_test_passes(written: Path) -> None:
    code = (written / "tests" / "test_hello_wiring.py").read_text(encoding="utf-8")
    namespace: dict[str, object] = {}
    exec(compile(code, "test_hello_wiring.py", "exec"), namespace)
    tests = [made for name, made in namespace.items() if name.startswith("test_") and callable(made)]
    assert len(tests) == 1
    asyncio.run(tests[0]())


async def test_the_row_adds_the_command_to_a_running_composition(written: Path) -> None:
    # not installed here, so the row names the module rather than the plugin's entry point
    layer = (
        (written / "hello.toml").read_text(encoding="utf-8").replace('"hello:hello"', f'"{_PACKAGE}:hello"')
    )
    (written / "row.toml").write_text(
        layer + '\n[[plugin]]\nid = "commands"\nuse = "commands:registry"\n', encoding="utf-8"
    )
    async with booted([written / "row.toml"], watch=None) as up:
        commands = up.runtime.root.get(COMMANDS)
        answer = await commands.run("/hello Ada")
    assert answer == "hello, Ada"
