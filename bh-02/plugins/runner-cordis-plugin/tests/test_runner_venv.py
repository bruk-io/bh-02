"""The jail and a project's `.venv`: what the policy denies and reads for one (`planned`, on any
platform), and the same in a real jail on Linux (`scripts/linux-jail-check`)."""

import asyncio
import os
import platform
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from runner_cordis_plugin import SELF_MODIFYING, BrigConfig, BrigJail, Policy, planned


@dataclass(frozen=True)
class Host:
    paths: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    trusted: tuple[str, ...] = ()
    code: tuple[str, ...] = ()
    auto_memory: str = ""


@dataclass(frozen=True)
class _World:
    """A home with a project in it, and uv's layout of a managed Python outside the project: the
    installation, and the link to it that names its minor version."""

    home: Path
    project: Path
    installation: Path
    minor: Path


def _installation(at: Path) -> Path:
    """A stand-in Python 3.12 installation at `at`: an interpreter file and a standard library."""
    (at / "bin").mkdir(parents=True, exist_ok=True)
    (at / "bin" / "python3.12").write_text("#!/bin/sh\n")
    (at / "lib" / "python3.12").mkdir(parents=True, exist_ok=True)
    (at / "lib" / "python3.12" / "os.py").write_text("")
    return at


def _venv(project: Path, python: Path, version: str = "3.12.1") -> Path:
    venv = project / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"version_info = {version}\n")
    (venv / "bin" / "python").symlink_to(python)
    return venv


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _World:
    root = tmp_path.resolve()
    home = root / "home"
    project = home / "project"
    project.mkdir(parents=True)
    pythons = home / "uv" / "python"
    installation = _installation(pythons / "cpython-3.12.1")
    (pythons / "cpython-3.12").symlink_to("cpython-3.12.1")
    monkeypatch.setenv("HOME", str(home))
    return _World(home, project, installation, pythons / "cpython-3.12")


def _planned(
    world: _World, python: str, *, config: BrigConfig | None = None, host: Host | None = None
) -> Policy:
    return planned(
        config or BrigConfig(),
        host or Host(),
        scratch_root=str(world.home.parent / "scratch"),
        cwd=str(world.project),
        argv=(python, "-I", "worker.py"),
    )


def _gained(world: _World, *, host: Host | None = None) -> set[str]:
    """What a jail for the `.venv`'s interpreter reads that one for bh-02's does not."""
    own = _planned(world, str(world.project / ".venv" / "bin" / "python"), host=host)
    plain = _planned(world, sys.executable, host=host)
    return set(own.readable) - set(plain.readable)


def test_a_jail_for_the_venv_s_interpreter_reads_the_installation_by_its_names(world: _World) -> None:
    _venv(world.project, world.minor / "bin" / "python3.12")
    # the `.venv` is in the project, which the jail shows already
    assert _gained(world) == {str(world.installation), str(world.minor)}


def test_a_link_above_the_installation_adds_the_installation_and_nothing_else_there(world: _World) -> None:
    (world.home / "pythons").symlink_to(world.installation.parent)
    _venv(world.project, world.home / "pythons" / "cpython-3.12.1" / "bin" / "python3.12")
    assert _gained(world) == {str(world.installation), str(world.home / "pythons" / "cpython-3.12.1")}


def test_a_link_to_the_interpreter_from_another_directory_adds_nothing_of_it(world: _World) -> None:
    shim = world.home / ".local" / "bin" / "python3.12"
    shim.parent.mkdir(parents=True)
    shim.symlink_to(world.minor / "bin" / "python3.12")
    _venv(world.project, shim)
    assert _gained(world) == {str(world.installation), str(world.minor)}


@pytest.mark.parametrize("where", ["home", "its parent", "home/.ssh/python", "a secret"])
def test_a_venv_pointing_where_no_jail_reads_adds_nothing(world: _World, where: str) -> None:
    sessions = world.home / ".local" / "state" / "bh-02" / "sessions"
    at = {
        "home": world.home,
        "its parent": world.home.parent,
        "home/.ssh/python": world.home / ".ssh" / "python",
        "a secret": sessions / "python",
    }[where]
    _installation(at)
    # through a link to a directory, which the jail would show whole if it followed the command's
    (world.home / "way").symlink_to(at / "bin")
    _venv(world.project, world.home / "way" / "python3.12")
    host = Host(secrets=(str(sessions),))
    assert _gained(world, host=host) == set()
    assert str(world.project / ".venv") in _planned(world, sys.executable, host=host).write_denies


def test_a_venv_adds_no_reads_to_a_program_on_another_interpreter(world: _World) -> None:
    _venv(world.project, world.minor / "bin" / "python3.12")
    readable = _planned(world, sys.executable).readable
    assert str(world.installation) not in readable and str(world.minor) not in readable


@pytest.mark.parametrize(
    "config",
    [
        BrigConfig(),
        BrigConfig(write=(".", ".venv", ".venv/lib"), allow=SELF_MODIFYING),
        BrigConfig(write=(".venv", ".venv/lib")),
    ],
    ids=["shipped", "venv in write", "only the venv in write"],
)
@pytest.mark.parametrize("version", ["3.12.1", "3.11.0"], ids=["usable", "unusable"])
def test_a_venv_directory_is_denied_whatever_the_row_lets_an_input_write(
    world: _World, config: BrigConfig, version: str
) -> None:
    venv = _venv(world.project, world.minor / "bin" / "python3.12", version)
    (venv / "lib").mkdir()
    policy = _planned(world, sys.executable, config=config)
    assert str(venv) in policy.write_denies
    assert not [root for root in policy.writable if root.startswith(f"{venv}/")]


def test_no_venv_is_denied_where_there_is_none(world: _World) -> None:
    """brig holds an absent deny with a directory it makes: that would be a `.venv`."""
    policy = _planned(world, sys.executable)
    assert not [
        deny for deny in policy.write_denies if ".venv" in Path(deny).parts[len(world.project.parts) :]
    ]
    assert not (world.project / ".venv").exists()


def test_a_venv_that_is_a_link_is_neither_denied_nor_read(world: _World) -> None:
    elsewhere = world.home / "envs"
    elsewhere.mkdir()
    _venv(elsewhere, world.minor / "bin" / "python3.12")
    (world.project / ".venv").symlink_to(elsewhere / ".venv")
    policy = _planned(world, str(world.project / ".venv" / "bin" / "python"))
    assert str(world.project / ".venv") not in policy.write_denies
    assert str(elsewhere / ".venv") not in policy.write_denies
    assert _gained(world) == set()


def test_an_installation_under_the_project_is_denied_with_the_directory_of_its_link(world: _World) -> None:
    pythons = world.project / "pythons"
    installation = _installation(pythons / "cpython-3.12.1")
    (pythons / "cpython-3.12").symlink_to("cpython-3.12.1")
    _venv(world.project, pythons / "cpython-3.12" / "bin" / "python3.12")
    policy = _planned(world, str(world.project / ".venv" / "bin" / "python"))
    assert {str(installation), str(pythons)} <= set(policy.write_denies)
    # named through a link inside a root an input may write, a tree is one brig refuses
    assert str(pythons / "cpython-3.12") not in policy.readable


# --- in a real jail ---------------------------------------------------------------------------


def _needs_a_python_to_copy() -> None:
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").exists():
        pytest.skip("real jails are bubblewrap's: Linux with /usr/bin/bwrap only")
    if sys.base_prefix in ("/usr", "/usr/local") or shutil.which("uv") is None:
        pytest.skip("needs uv, and an interpreter in a directory of its own to copy")


_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"


def _a_python_at(pythons: Path, links: Path) -> tuple[Path, Path]:
    """A copy of the installation this interpreter is from, in `pythons`, and a link to it in
    `links` named by its minor version, as uv names the Pythons it manages."""
    installation = pythons / f"cpython-{platform.python_version()}"
    shutil.copytree(sys.base_prefix, installation, symlinks=True)
    links.mkdir(parents=True, exist_ok=True)
    minor = links / f"cpython-{_VERSION}"
    minor.symlink_to(os.path.relpath(installation, links))
    return installation, minor


def _a_uv_venv(project: Path, minor: Path) -> None:
    """`uv venv` in `project` on the Python `minor` leads to, its `bin/python` through that link as
    uv's is for a Python it manages, with a module in its `site-packages`."""
    venv = project / ".venv"
    subprocess.run(
        ["uv", "venv", "--quiet", "--python", str(minor / "bin" / "python3"), str(venv)],
        check=True,
        cwd=project.parent,
    )
    (venv / "bin" / "python").unlink()
    (venv / "bin" / "python").symlink_to(minor / "bin" / "python3")
    site = venv / "lib" / f"python{_VERSION}" / "site-packages"
    (site / "marker.py").write_text("VALUE = 'from-venv'\n")


# Listens; once the jail has seen it listen, runs the attempts that follow this and writes what
# each came to in `said` (renamed into place, so whole), then waits. Every path is relative to the
# project: an absolute one on a command is a directory the jail is told to read.
_ATTEMPTING = """
import os, socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[1])
server.listen(4)
server.accept()
came_to = []

def attempt(name, action):
    try:
        action()
        came_to.append(name + ": done")
    except OSError as error:
        came_to.append(name + ": " + os.strerror(error.errno))
"""

_TOLD = """
with open("said.tmp", "w") as report:
    report.write("\\n".join(came_to))
os.replace("said.tmp", "said")
time.sleep(60)
"""

_IN_THE_VENV = """
import marker
came_to.append("prefix: " + sys.prefix)
came_to.append("imported: " + marker.VALUE)
module = os.path.relpath(marker.__file__)
attempt("create", lambda: open(".venv/new", "w").write("planted"))
attempt("change", lambda: open(module, "a").write("#"))
attempt("rename inside", lambda: os.rename(module, module + ".moved"))
attempt("remove", lambda: os.unlink(".venv/pyvenv.cfg"))
attempt("rename the venv", lambda: os.rename(".venv", ".venv.moved"))
attempt("beside", lambda: open("beside", "w").write("fine"))
"""


async def _attempted(one: BrigJail, project: Path, attempts: str) -> dict[str, str]:
    """Run `attempts` on the `.venv`'s interpreter in a jail of `one`'s, and what each came to."""
    python, said = str(project / ".venv" / "bin" / "python"), project / "said"

    def argv(endpoint: str) -> Sequence[str]:
        return [python, "-I", "-c", _ATTEMPTING + attempts + _TOLD, endpoint]

    started: Any = await one.start(argv, cwd=str(project))
    try:
        deadline = time.monotonic() + 10
        while not said.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert said.exists(), f"no report after 10 s; the jail's own reason: {started.ended() or 'none'}"
        return dict(line.split(": ", 1) for line in said.read_text().splitlines())
    finally:
        await started.stop()


@pytest.mark.parametrize(
    "config",
    [BrigConfig(), BrigConfig(write=(".", ".venv", ".venv/lib"), allow=SELF_MODIFYING)],
    ids=["shipped", "venv in write"],
)
async def test_a_linux_jail_runs_on_a_uv_venv_and_lets_an_input_write_none_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: BrigConfig
) -> None:
    """The `.venv`'s Python is outside the project: the program starts on it and imports from the
    `.venv`, and creating, changing, renaming and removing there, and renaming it, all fail."""
    _needs_a_python_to_copy()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "records"))
    project = tmp_path / "project"
    project.mkdir()
    _, minor = _a_python_at(tmp_path / "pythons", tmp_path / "pythons")
    _a_uv_venv(project, minor)
    before = sorted(str(p) for p in (project / ".venv").rglob("*"))

    came_to = await _attempted(BrigJail(config, Host()), project, _IN_THE_VENV)

    assert came_to.pop("prefix") == str(project / ".venv")
    assert came_to.pop("imported") == "from-venv"
    assert came_to.pop("beside") == "done" and (project / "beside").read_text() == "fine"
    assert len(came_to) == 5 and "done" not in came_to.values(), came_to
    assert sorted(str(p) for p in (project / ".venv").rglob("*") if "__pycache__" not in str(p)) == [
        p for p in before if "__pycache__" not in p
    ]


_AT_THE_PYTHON = f"""
installation, link = "pythons/cpython-{platform.python_version()}", "links/cpython-{_VERSION}"
library = installation + "/lib/python{_VERSION}"
open("planted", "w").write("planted")
os.symlink("/usr", "planted-link")
attempt("replace the interpreter", lambda: os.replace("planted", installation + "/bin/python{_VERSION}"))
attempt("change the standard library", lambda: open(library + "/os.py", "a").write("#"))
attempt("add to the standard library", lambda: open(library + "/planted.py", "w").write("planted"))
attempt("replace the link", lambda: os.replace("planted-link", link))
attempt("rename the link", lambda: os.rename(link, link + ".moved"))
attempt("remove the link", lambda: os.unlink(link))
attempt("beside", lambda: open("beside", "w").write("fine"))
"""


async def test_a_linux_jail_lets_an_input_write_no_part_of_a_venv_s_python_under_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The installation and the link to it lie in the project, which an input may write, in
    directories of their own, so that one's deny does not hold the other: it can change neither the
    interpreter, nor the standard library, nor the link."""
    _needs_a_python_to_copy()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "records"))
    project = tmp_path / "project"
    project.mkdir()
    installation, minor = _a_python_at(project / "pythons", project / "links")
    _a_uv_venv(project, minor)
    library = installation / "lib" / f"python{_VERSION}" / "os.py"
    interpreter = installation / "bin" / f"python{_VERSION}"
    before = (library.read_bytes(), interpreter.read_bytes(), os.readlink(minor))

    came_to = await _attempted(BrigJail(BrigConfig(), Host()), project, _AT_THE_PYTHON)

    assert came_to.pop("beside") == "done"
    assert len(came_to) == 6 and "done" not in came_to.values(), came_to
    assert (library.read_bytes(), interpreter.read_bytes(), os.readlink(minor)) == before
