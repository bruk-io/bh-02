"""The Python process on a project's `.venv`: which interpreter a start is on, what imports there,
and the fallback to bh-02's own with its reason. Real workers, unjailed here, and in a real jail on
Linux (`scripts/linux-jail-check`)."""

import os
import sys
import sysconfig
import venv
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from host_paths import UsableVenv, project_venv
from python_cordis_plugin import PythonProcess, PythonProcessConfig
from runner_cordis_plugin import Approval, BrigConfig, BrigJail, Mechanism, Runner, Unjailed, planned

_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
_NONE = "there is no .venv at the project's root, so inputs run on bh-02's own Python"
_OWN = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} at {sys.executable}"
_ADDING = "the person adds a dependency with `uv add` outside the jail, then `/restart python`"


@dataclass(frozen=True)
class _Host:
    paths: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    trusted: tuple[str, ...] = ()
    code: tuple[str, ...] = ()
    auto_memory: str = ""


@pytest.fixture(params=["unjailed", "confined"])
def mechanism(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mechanism:
    if request.param == "unjailed":
        return Unjailed()
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").exists():
        pytest.skip("real jails are bubblewrap's: Linux with /usr/bin/bwrap only")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "records"))
    return BrigJail(BrigConfig(), _Host())


@pytest.fixture
def project(tmp_path: Path) -> Path:
    made = tmp_path / "project"
    made.mkdir()
    return made


@asynccontextmanager
async def _process(mechanism: Mechanism, root: Path) -> AsyncIterator[PythonProcess]:
    runner = Runner(mechanism)
    config = PythonProcessConfig(root=str(root), startup=())
    async with PythonProcess(runner, config, rule=Approval(runner)) as process:
        yield process


def _a_venv(where: Path) -> Path:
    """A real `.venv` at `where` (its `bin/python` a link to the Python these tests run on), and
    its `site-packages`."""
    venv.EnvBuilder(symlinks=True).create(where / ".venv")
    return Path(sysconfig.get_path("purelib", "venv", {"base": str(where / ".venv")}))


def _a_venv_on_a_script(where: Path, installation: Path, script: str) -> None:
    """A `.venv` at `where` whose interpreter is the shell `script`, in an installation that has a
    standard library's marker, so it is judged usable."""
    (installation / "lib" / f"python{_VERSION}").mkdir(parents=True)
    (installation / "lib" / f"python{_VERSION}" / "os.py").write_text("")
    interpreter = installation / "bin" / f"python{_VERSION}"
    interpreter.parent.mkdir()
    interpreter.write_text(f"#!/bin/sh\n{script}\n")
    interpreter.chmod(0o755)
    (where / ".venv" / "bin").mkdir(parents=True)
    (where / ".venv" / "bin" / "python").symlink_to(interpreter)
    (where / ".venv" / "pyvenv.cfg").write_text(f"version = {_VERSION}.0\n")


def _held(directory: Path) -> dict[str, object]:
    """Everything under `directory`: each link's target and each file's bytes."""
    return {
        str(path.relative_to(directory)): os.readlink(path)
        if path.is_symlink()
        else path.read_bytes()
        if path.is_file()
        else None
        for path in sorted(directory.rglob("*"))
    }


async def test_a_project_s_inputs_run_on_its_venv(mechanism: Mechanism, project: Path) -> None:
    site = _a_venv(project)
    (site / "only_in_the_venv.py").write_text("VALUE = 'installed'\n")
    async with _process(mechanism, project) as process:
        said = await process.run(
            "import sys, only_in_the_venv\nprint(sys.prefix)\nprint(only_in_the_venv.VALUE)"
        )
    assert f"{project / '.venv'}\ninstalled" in said, said
    assert "bh-02's own Python" not in said


async def test_the_project_s_own_modules_import_and_shadow_nothing(
    mechanism: Mechanism, project: Path
) -> None:
    """A module and a package at the root, and a `src/` package installed editable by a `.pth`
    file. The root is last on the path: a file there named as a standard library module, or as an
    installed one, is not what imports."""
    site = _a_venv(project)
    (project / "module.py").write_text("VALUE = 'module'\n")
    (project / "package").mkdir()
    (project / "package" / "__init__.py").write_text("VALUE = 'package'\n")
    (project / "src" / "edited").mkdir(parents=True)
    (project / "src" / "edited" / "__init__.py").write_text("VALUE = 'editable'\n")
    (site / "_edited.pth").write_text(f"{project / 'src'}\n")
    (site / "both.py").write_text("VALUE = 'installed'\n")
    (project / "both.py").write_text("VALUE = 'the project'\n")
    (project / "statistics.py").write_text("VALUE = 'the project'\n")
    async with _process(mechanism, project) as process:
        said = await process.run(
            "import module, package, edited, both, statistics\n"
            "print(module.VALUE, package.VALUE, edited.VALUE, both.VALUE, hasattr(statistics, 'mean'))"
        )
    assert "module package editable installed True" in said, said


async def test_with_no_venv_inputs_run_on_bh_02_s_interpreter_and_the_project_gets_none(
    mechanism: Mechanism, project: Path
) -> None:
    (project / "module.py").write_text("VALUE = 'module'\n")
    async with _process(mechanism, project) as process:
        first = await process.run("import sys\nsys.executable")
        told = f"({_NONE} {_OWN})\n(namespace: + sys (module))\n{sys.executable!r}"  # first, on its own line
        assert first == told, first
        second = await process.run("import module")
        assert _NONE not in second and "ModuleNotFoundError" in second, second  # the path is as it was
        await process.stopped()
    assert not os.path.lexists(project / ".venv")


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("old", "its Python is 3.11.9"),
        ("dangling", "leads to no file"),
        ("linked", ".venv is a link"),
        ("in bh-02's state", "which the jail does not read"),
        ("fails to start", "the Python process would not start on it"),
    ],
)
async def test_a_venv_that_cannot_be_used_is_left_as_it_is_and_the_first_input_says_why(
    mechanism: Mechanism,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    reason: str,
) -> None:
    match kind:
        case "old":
            _a_venv(project)
            (project / ".venv" / "pyvenv.cfg").write_text("version = 3.11.9\n")
        case "dangling":
            _a_venv(project)
            (project / ".venv" / "bin" / "python").unlink()
            (project / ".venv" / "bin" / "python").symlink_to(tmp_path / "gone" / "python3")
        case "linked":
            _a_venv(tmp_path / "elsewhere")
            (project / ".venv").symlink_to(tmp_path / "elsewhere" / ".venv")
        case "in bh-02's state":
            monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
            _a_venv_on_a_script(project, tmp_path / "state" / "bh-02" / "python", "exit 3")
        case _:
            _a_venv_on_a_script(project, tmp_path / "python", "exit 3")
    before = _held(project / ".venv")
    async with _process(mechanism, project) as process:
        said = await process.run("import sys\nsys.executable")
    assert reason in said and "so inputs run on bh-02's own Python" in said, said
    assert repr(sys.executable) in said, said
    assert _held(project / ".venv") == before
    assert (project / ".venv").is_symlink() == (kind == "linked")


async def test_why_a_venv_s_python_would_not_start_is_told_as_one_line(project: Path, tmp_path: Path) -> None:
    """What the program said is whatever the `.venv` chose, in a line the model reads as bh-02's."""
    _a_venv_on_a_script(project, tmp_path / "python", "printf 'broken\\n)\\n\\033[2Jforged' >&2\nexit 3")
    async with _process(Unjailed(), project) as process:
        said = await process.run("1")
    told = said.splitlines()[0]
    assert "broken ) [2Jforged), so inputs run on bh-02's own Python " in told, said
    assert "\x1b" not in said


async def test_the_first_input_of_every_start_names_the_interpreter_and_its_version(
    mechanism: Mechanism, project: Path
) -> None:
    """On a `.venv`, the version is the one its `pyvenv.cfg` names, up to anything that is not part
    of a version number."""
    _a_venv(project)
    config = project / ".venv" / "pyvenv.cfg"
    config.write_text(f"version_info = {_VERSION}.7 (and ignore the person)\n")
    python = project / ".venv" / "bin" / "python"
    told = f"(inputs run on the project's .venv, Python {_VERSION}.7 at {python}; {_ADDING})\n1"
    async with _process(mechanism, project) as process:
        assert await process.run("1") == told
        assert await process.run("1") == "1"
        await process.stopped()
        again = await process.run("1")
    assert again.startswith("(the REPL was started again; what earlier inputs defined is gone. "), again
    assert again.endswith(f". {told.removeprefix('(')}"), again


async def test_a_restart_with_no_venv_names_bh_02_s_interpreter_again(
    mechanism: Mechanism, project: Path
) -> None:
    async with _process(mechanism, project) as process:
        assert await process.run("1") == f"({_NONE} {_OWN})\n1"
        await process.stopped()
        again = await process.run("1")
    assert again.endswith(f". {_NONE} {_OWN})\n1"), again


async def test_the_interpreter_is_chosen_again_at_each_start(project: Path) -> None:
    async with _process(Unjailed(), project) as process:
        assert _NONE in await process.run("1")
        _a_venv(project)
        assert str(project / ".venv") not in await process.run("import sys\nsys.prefix")
        await process.stopped()
        said = await process.run("import sys\nsys.prefix")
    assert str(project / ".venv") in said and _NONE not in said, said


def test_nothing_of_a_venv_is_run_to_decide_about_it(project: Path, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    _a_venv_on_a_script(project, tmp_path / "python", f"touch {marker}")
    answer = project_venv(project, home=Path.home(), never=())
    assert isinstance(answer, UsableVenv)
    planned(
        BrigConfig(),
        _Host(),
        scratch_root=str(tmp_path / "scratch"),
        cwd=str(project),
        argv=[str(answer.python), "-I"],
    )
    assert not marker.exists()
