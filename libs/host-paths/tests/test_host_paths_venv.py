"""`project_venv`: which interpreter a project's `.venv` gives, held to `.venv`s and installations
made in a temporary directory: the two layouts that make them, every reason one is refused, and
what a way made of links never adds to what a jail would read."""

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from host_paths import NoVenv, UnusableVenv, UsableVenv, project_venv


@dataclass(frozen=True)
class _World:
    """A home with a project in it, and uv's layout of a managed Python outside the project."""

    home: Path
    project: Path
    installation: Path  # .../cpython-3.12.1
    minor: Path  # .../cpython-3.12, a link to it


def _installation(at: Path, version: str = "3.12") -> Path:
    """A Python installation at `at`: `bin/python<version>`, a script, and its standard library."""
    (at / "bin").mkdir(parents=True)
    (at / "bin" / f"python{version}").write_text("#!/bin/sh\n")
    (at / "bin" / f"python{version}").chmod(0o755)
    (at / "lib" / f"python{version}").mkdir(parents=True)
    (at / "lib" / f"python{version}" / "os.py").write_text("")
    return at


def _world(tmp_path: Path) -> _World:
    home = tmp_path / "home"
    project = home / "project"
    project.mkdir(parents=True)
    pythons = home / ".local" / "share" / "uv" / "python"
    installation = _installation(pythons / "cpython-3.12.1")
    (pythons / "cpython-3.12").symlink_to("cpython-3.12.1")
    return _World(home, project, installation, pythons / "cpython-3.12")


def _venv(project: Path, python: Path | str, config: str = "version_info = 3.12.1\n") -> Path:
    """A `.venv` in `project` whose `bin/python` is a link to `python`."""
    venv = project / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(config)
    (venv / "bin" / "python").symlink_to(python)
    return venv


def _asked(world: _World, *, never: tuple[Path, ...] = ()) -> NoVenv | UnusableVenv | UsableVenv:
    return project_venv(world.project, home=world.home, never=never)


def _refused(answer: NoVenv | UnusableVenv | UsableVenv) -> str:
    assert isinstance(answer, UnusableVenv), answer
    return answer.reason


def test_a_project_with_no_venv_has_none(tmp_path: Path) -> None:
    world = _world(tmp_path)
    assert _asked(world) == NoVenv()
    assert not (world.project / ".venv").exists()


def test_a_venv_as_uv_writes_it_is_usable(tmp_path: Path) -> None:
    world = _world(tmp_path)
    config = (
        f"home = {world.minor}/bin\nimplementation = CPython\nuv = 0.9.0\nversion_info = 3.12.1\n"
        "include-system-site-packages = false\n"
    )
    venv = _venv(world.project, world.minor / "bin" / "python3.12", config)
    assert _asked(world) == UsableVenv(
        python=venv / "bin" / "python",
        version="3.12.1",
        interpreter=world.installation / "bin" / "python3.12",
        installation=world.installation,
        trees=(world.installation, world.minor),
        links=(venv / "bin" / "python", world.minor),
    )


def test_a_venv_as_the_venv_module_writes_it_is_usable(tmp_path: Path) -> None:
    world = _world(tmp_path)
    real = world.installation / "bin" / "python3.12"
    venv = _venv(
        world.project,
        "python3.12",
        f"home = {real.parent}\ninclude-system-site-packages = false\nversion = 3.12.1\n",
    )
    (venv / "bin" / "python3.12").symlink_to(real)
    (venv / "lib64").symlink_to("lib")
    answer = _asked(world)
    assert isinstance(answer, UsableVenv), answer
    assert (answer.version, answer.interpreter, answer.trees) == ("3.12.1", real, (world.installation,))
    assert answer.links == (venv / "bin" / "python", venv / "bin" / "python3.12")


@pytest.mark.parametrize("written", ["3.12", "3.12.1.final.0", "3.12.0rc2"])
def test_every_way_a_version_is_written_is_read(tmp_path: Path, written: str) -> None:
    world = _world(tmp_path)
    _venv(world.project, world.installation / "bin" / "python3.12", f"Version_Info = {written}\n")
    answer = _asked(world)
    assert isinstance(answer, UsableVenv), answer
    assert answer.version == written


def test_a_venv_that_is_a_link_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    elsewhere = world.home / "envs"
    elsewhere.mkdir()
    _venv(elsewhere, world.installation / "bin" / "python3.12")
    (world.project / ".venv").symlink_to(elsewhere / ".venv")
    assert _refused(_asked(world)) == ".venv is a link, which the jail cannot hold in place"


def test_a_venv_that_is_a_file_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    (world.project / ".venv").write_text("")
    assert "not a directory" in _refused(_asked(world))


@pytest.mark.parametrize(
    ("made", "says"),
    [
        ("absent", "is not there"),
        ("link", "is a link"),
        ("pipe", "not a regular file"),
        ("large", "larger than"),
        ("empty", "names no Python version"),
        ("words", "names no Python version"),
    ],
)
def test_a_config_that_gives_no_version_is_refused(tmp_path: Path, made: str, says: str) -> None:
    world = _world(tmp_path)
    config = _venv(world.project, world.installation / "bin" / "python3.12") / "pyvenv.cfg"
    config.unlink()
    match made:
        case "link":
            (world.project / "cfg").write_text("version = 3.12.1\n")
            config.symlink_to(world.project / "cfg")
        case "pipe":
            os.mkfifo(config)  # nothing writes it: a read that waited would hang the test
        case "large":
            config.write_text("version = 3.12.1\n" + "#" * 70_000)
        case "empty":
            config.write_text("")
        case "words":
            config.write_text("version = the newest\n")
        case _:
            pass
    assert says in _refused(_asked(world))


@pytest.mark.parametrize("version", ["3.11.9", "2.7.18"])
def test_a_python_older_than_3_12_is_refused(tmp_path: Path, version: str) -> None:
    world = _world(tmp_path)
    _venv(world.project, world.installation / "bin" / "python3.12", f"version_info = {version}\n")
    assert f"its Python is {version}" in _refused(_asked(world))


@pytest.mark.parametrize("made", ["dangling", "loop", "absent", "directory"])
def test_an_interpreter_that_leads_to_no_file_is_refused(tmp_path: Path, made: str) -> None:
    world = _world(tmp_path)
    python = _venv(world.project, "gone") / "bin" / "python"
    match made:
        case "loop":
            python.unlink()
            python.symlink_to("python")
        case "absent":
            python.unlink()
        case "directory":
            python.unlink()
            python.mkdir()
        case _:
            pass
    assert "leads to no file" in _refused(_asked(world))


def test_an_interpreter_that_is_a_copy_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    python = _venv(world.project, "gone") / "bin" / "python"
    python.unlink()
    python.write_text("#!/bin/sh\n")
    assert "--copies" in _refused(_asked(world))


def test_an_installation_without_that_version_s_standard_library_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    _venv(world.project, world.installation / "bin" / "python3.12", "version_info = 3.13.0\n")
    assert "not a Python 3.13 installation" in _refused(_asked(world))


def test_a_free_threaded_installation_is_taken(tmp_path: Path) -> None:
    world = _world(tmp_path)
    free = _installation(world.home / "cpython-3.13t", "3.13t")
    _venv(world.project, free / "bin" / "python3.13t", "version_info = 3.13.0\n")
    assert isinstance(_asked(world), UsableVenv)


@pytest.mark.parametrize("parent", [False, True])
def test_an_installation_that_is_the_home_directory_or_holds_it_is_refused(
    tmp_path: Path, parent: bool
) -> None:
    world = _world(tmp_path)
    installation = _installation(tmp_path) if parent else _installation(world.home)
    _venv(world.project, installation / "bin" / "python3.12")
    assert "home directory or holds it" in _refused(_asked(world))


@pytest.mark.parametrize("where", [".ssh", ".ssh/python", ".local/state/bh-02/sessions/python"])
def test_an_installation_at_or_under_a_path_no_jail_reads_is_refused(tmp_path: Path, where: str) -> None:
    world = _world(tmp_path)
    installation = _installation(world.home / where)
    _venv(world.project, installation / "bin" / "python3.12")
    never = (world.home / ".ssh", world.home / ".local" / "state" / "bh-02" / "sessions")
    assert "which the jail does not read" in _refused(_asked(world, never=never))


def test_a_path_no_jail_reads_is_refused_as_what_it_resolves_to_too(tmp_path: Path) -> None:
    world = _world(tmp_path)
    installation = _installation(world.home / "dotfiles" / "aws" / "python")
    (world.home / ".aws").symlink_to(world.home / "dotfiles" / "aws")
    _venv(world.project, installation / "bin" / "python3.12")
    assert "which the jail does not read" in _refused(_asked(world, never=(world.home / ".aws",)))


def test_a_way_to_an_installation_through_a_path_no_jail_reads_is_refused(tmp_path: Path) -> None:
    world = _world(tmp_path)
    (world.home / ".ssh").mkdir()
    (world.home / ".ssh" / "python").symlink_to(world.installation)
    _venv(world.project, world.home / ".ssh" / "python" / "bin" / "python3.12")
    assert "which the jail does not read" in _refused(_asked(world, never=(world.home / ".ssh",)))


@pytest.mark.parametrize("holds", [False, True])
def test_an_installation_that_is_the_project_or_holds_it_is_refused(tmp_path: Path, holds: bool) -> None:
    world = _world(tmp_path)
    if holds:
        installation = _installation(world.home / "both")
        project = installation / "project"
        project.mkdir()
        world = _World(world.home, project, world.installation, world.minor)
    else:
        installation = _installation(world.project)
    _venv(world.project, installation / "bin" / "python3.12")
    assert "is the project or holds it" in _refused(_asked(world))


def test_a_link_to_a_wider_directory_adds_only_the_installation_by_that_name(tmp_path: Path) -> None:
    """A link on the way that leads above the installation: naming it would show a jail everything
    there, so only the installation by that name is in `trees`."""
    world = _world(tmp_path)
    (world.home / "pythons").symlink_to(world.installation.parent)
    venv = _venv(world.project, world.home / "pythons" / "cpython-3.12.1" / "bin" / "python3.12")
    answer = _asked(world)
    assert isinstance(answer, UsableVenv), answer
    assert answer.trees == (world.installation, world.home / "pythons" / "cpython-3.12.1")
    assert answer.links == (venv / "bin" / "python", world.home / "pythons")


def test_a_link_to_the_interpreter_from_elsewhere_adds_nothing_of_where_it_is(tmp_path: Path) -> None:
    """uv's `~/.local/bin/python3.12`: a link to a file, in a directory that is no part of the
    installation."""
    world = _world(tmp_path)
    shim = world.home / ".local" / "bin" / "python3.12"
    shim.parent.mkdir(parents=True)
    shim.symlink_to(world.minor / "bin" / "python3.12")
    _venv(world.project, shim)
    answer = _asked(world)
    assert isinstance(answer, UsableVenv), answer
    assert answer.trees == (world.installation, world.minor)
    assert shim in answer.links


def test_only_the_project_root_s_venv_is_looked_at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path)
    above = _venv(world.home, world.installation / "bin" / "python3.12")  # a parent's `.venv`
    monkeypatch.setenv("VIRTUAL_ENV", str(above))
    assert _asked(world) == NoVenv()
    own = _venv(world.project, world.installation / "bin" / "python3.12")
    answer = _asked(world)
    assert isinstance(answer, UsableVenv), answer
    assert answer.python == own / "bin" / "python"


def test_a_project_reached_through_a_link_is_answered_as_it_resolves(tmp_path: Path) -> None:
    world = _world(tmp_path)
    _venv(world.project, world.installation / "bin" / "python3.12")
    (tmp_path / "named").symlink_to(world.project)
    answer = project_venv(tmp_path / "named", home=world.home, never=())
    assert isinstance(answer, UsableVenv), answer
    assert answer.python == world.project / ".venv" / "bin" / "python"


def test_nothing_of_the_venv_is_run(tmp_path: Path) -> None:
    world = _world(tmp_path)
    marker = tmp_path / "ran"
    (world.installation / "bin" / "python3.12").write_text(f"#!/bin/sh\ntouch {marker}\n")
    _venv(world.project, world.installation / "bin" / "python3.12")
    assert isinstance(_asked(world), UsableVenv)
    assert not marker.exists()
