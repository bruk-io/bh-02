"""Which interpreter a project's `.venv` gives bh-02, or why it gives none; and the credential paths
no jail reads.

Only `<root>/.venv` is looked at: `VIRTUAL_ENV`, an activated environment and a `.venv` in a parent
directory change nothing. The model may have written it (a project with no `.venv` is writable
there), so nothing in it is trusted and nothing of it is run:

- `pyvenv.cfg` is read through no link, up to a cap, and a pipe in its place is never waited on
  (`read_beneath`);
- `bin/python` is followed by reading links, never by starting it;
- the installation the interpreter's file is in is taken only when it holds the standard library of
  the version `pyvenv.cfg` names and is nothing a jail must keep from an input: not the home
  directory or a parent of it, not at or under a credential or a secret, and not the project or a
  parent of it (which would have to be read-only). So a `.venv` cannot widen what a jail reads past
  a Python installation.

`project_venv` reads (`_read`) and decides (`_decided`, pure). The answer is `NoVenv`,
`UnusableVenv` with the reason, or `UsableVenv`. Both the python and the runner plugin need the same
answer and may not import each other, so it is here.
"""

import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePosixPath
from typing import Final, assert_never

from host_paths.beneath import Link, NotOneFile, TooLarge, read_beneath
from host_paths.paths import MOST_LINKS, roots

__all__ = ["CREDENTIALS", "NoVenv", "UnusableVenv", "UsableVenv", "project_venv"]

#: What under the home directory an input may not read: the person's credentials (keys, tokens,
#: cloud and registry logins, Claude Code's own). Relative to the home directory.
CREDENTIALS: Final[tuple[str, ...]] = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".netrc",
    ".config/gh",
    ".docker",
    ".kube",
    ".npmrc",
    ".git-credentials",
    ".config/gcloud",
    ".claude",
    ".claude.json",
)

_OLDEST: Final = (3, 12)  # the oldest Python the worker runs on
_CONFIG_CAP: Final = 64 * 1024  # a pyvenv.cfg is a few lines


@dataclass(frozen=True, slots=True)
class NoVenv:
    """The project has no `.venv`: nothing is at that name."""


@dataclass(frozen=True, slots=True)
class UnusableVenv:
    """There is a `.venv`, and bh-02 does not run on it: `reason`, for the person."""

    reason: str


@dataclass(frozen=True, slots=True)
class UsableVenv:
    """A `.venv` to run on. `python`: its `bin/python`, as the program is started. `version`: as
    `pyvenv.cfg` writes it. `interpreter`: the file `python` leads to. `installation`: the Python
    installation that file is in. `trees`: the installation by every name the way from `python`
    reaches it by, itself first (uv's `cpython-3.12-<platform>` is a link to it): what a jail must
    show besides the `.venv`, and nothing else of where those names are. `links`: where each link on
    the way sits, which is what an input must not be able to change."""

    python: Path
    version: str
    interpreter: Path
    installation: Path
    trees: tuple[Path, ...]
    links: tuple[Path, ...]


class _Entry(Enum):
    """What is at `<root>/.venv`."""

    ABSENT = auto()
    LINK = auto()
    DIRECTORY = auto()
    OTHER = auto()


@dataclass(frozen=True, slots=True)
class _Found:
    """What `_read` read of a project's `.venv`, for `_decided`. Paths are absolute. `config`:
    `pyvenv.cfg`'s bytes, or why they were not read. `interpreter`: the file `bin/python` leads to,
    or None when it leads to no file. `trees`: each name the way reaches the installation's place by,
    with where it resolves. `stdlibs`: the names under the installation's `lib` that hold an `os.py`.
    `home` and `never`: each as named and as resolved."""

    root: PurePosixPath
    entry: _Entry
    config: bytes | str = ""
    python: PurePosixPath = PurePosixPath()
    interpreter: PurePosixPath | None = None
    links: tuple[PurePosixPath, ...] = ()
    trees: tuple[tuple[PurePosixPath, PurePosixPath], ...] = ()
    stdlibs: tuple[str, ...] = ()
    home: tuple[PurePosixPath, ...] = ()
    never: tuple[PurePosixPath, ...] = ()


def project_venv(root: Path, *, home: Path, never: Sequence[Path]) -> NoVenv | UnusableVenv | UsableVenv:
    """The interpreter the `.venv` at `root` gives, or why it gives none. `home` is the person's home
    directory, and `never` the absolute paths no jail may read (the credentials under it, bh-02's
    secrets): an installation at or under one is refused. Reads the filesystem and runs nothing."""
    return _decided(_read(root, home, never))


def _decided(found: _Found) -> NoVenv | UnusableVenv | UsableVenv:
    """What `found` gives: the first reason that refuses it, else the interpreter."""
    match found.entry:
        case _Entry.ABSENT:
            return NoVenv()
        case _Entry.LINK:
            return UnusableVenv(".venv is a link, which the jail cannot hold in place")
        case _Entry.OTHER:
            return UnusableVenv(".venv is not a directory that can be read")
        case _Entry.DIRECTORY:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    if isinstance(found.config, str):
        return UnusableVenv(f".venv/pyvenv.cfg {found.config}, so its Python version is not known")
    version = _version(found.config)
    if version is None:
        return UnusableVenv(".venv/pyvenv.cfg names no Python version (`version_info` or `version`)")
    written, number = version
    if number < _OLDEST:
        return UnusableVenv(
            f"its Python is {written}, and the Python process needs {_OLDEST[0]}.{_OLDEST[1]} or newer"
        )
    if found.interpreter is None:
        return UnusableVenv("its interpreter, .venv/bin/python, leads to no file")
    installation = found.interpreter.parent.parent
    wanted = f"python{number[0]}.{number[1]}"
    if wanted not in found.stdlibs and f"{wanted}t" not in found.stdlibs:
        return UnusableVenv(
            f"its interpreter is {found.interpreter}, and {installation} is not a Python "
            f"{number[0]}.{number[1]} installation: there is no standard library at "
            f"{installation / 'lib' / wanted} (a venv made with --copies is like that)"
        )
    if any(home.is_relative_to(installation) for home in found.home):
        return UnusableVenv(
            f"its Python installation, {installation}, is the home directory or holds it, "
            "which the jail does not read"
        )
    trees = (installation, *(tree for tree, resolved in found.trees if resolved == installation))
    for tree in trees:
        for secret in found.never:
            if tree.is_relative_to(secret):
                return UnusableVenv(
                    f"its Python installation, {tree}, is at or under {secret}, which the jail does not read"
                )
    if found.root.is_relative_to(installation):
        return UnusableVenv(
            f"its Python installation, {installation}, is the project or holds it, "
            "and the jail would have to keep it read-only"
        )
    return UsableVenv(
        python=Path(found.python),
        version=written,
        interpreter=Path(found.interpreter),
        installation=Path(installation),
        trees=tuple(Path(tree) for tree in dict.fromkeys(trees)),
        links=tuple(Path(link) for link in found.links),
    )


def _version(config: bytes) -> tuple[str, tuple[int, int]] | None:
    """The Python version `pyvenv.cfg` names, as written and as (major, minor): `version_info` (uv
    and virtualenv), else `version` (`venv`). None when neither names one. Read as `site` reads the
    file: `key = value` a line, the key's case not counting."""
    named: dict[str, str] = {}
    for line in config.decode("utf-8", errors="replace").splitlines():
        key, _, value = line.partition("=")
        named[key.strip().lower()] = value.strip()
    written = named.get("version_info") or named.get("version") or ""
    matched = re.match(r"(\d{1,3})\.(\d{1,3})(?!\d)", written)
    return (written, (int(matched[1]), int(matched[2]))) if matched else None


def _read(root: Path, home: Path, never: Sequence[Path]) -> _Found:
    """What `_decided` needs of the `.venv` at `root`, read through `lstat`, links and the one
    opener beneath a root."""
    top = root.resolve()
    where = PurePosixPath(top)
    entry = _entry(top / ".venv")
    if entry is not _Entry.DIRECTORY:
        return _Found(where, entry)
    python = top / ".venv" / "bin" / "python"
    links, spellings = _way(python)
    end = Path(os.path.realpath(python))
    interpreter = end if end.is_file() else None
    trees = [Path(spelled).parent.parent for spelled in spellings]
    return _Found(
        root=where,
        entry=entry,
        config=_config(top),
        python=PurePosixPath(python),
        interpreter=None if interpreter is None else PurePosixPath(interpreter),
        links=tuple(PurePosixPath(link) for link in links),
        trees=tuple((PurePosixPath(tree), PurePosixPath(os.path.realpath(tree))) for tree in trees),
        stdlibs=()
        if interpreter is None
        else tuple(each.parent.name for each in interpreter.parent.parent.glob("lib/python*/os.py")),
        home=tuple(PurePosixPath(each) for each in roots(home)),
        never=tuple(PurePosixPath(each) for path in never for each in roots(path)),
    )


def _entry(venv: Path) -> _Entry:
    try:
        mode = os.lstat(venv).st_mode
    except FileNotFoundError:
        return _Entry.ABSENT
    except OSError:
        return _Entry.OTHER
    if stat.S_ISLNK(mode):
        return _Entry.LINK
    return _Entry.DIRECTORY if stat.S_ISDIR(mode) else _Entry.OTHER


def _config(root: Path) -> bytes | str:
    """`<root>/.venv/pyvenv.cfg`'s bytes, read through no link, or why not."""
    try:
        read = read_beneath(root, [".venv", "pyvenv.cfg"], cap=_CONFIG_CAP)
    except FileNotFoundError:
        return "is not there"
    except NotOneFile:
        return "is not a regular file with one name"
    except TooLarge:
        return f"is larger than {_CONFIG_CAP:,} bytes"
    except OSError as error:
        return f"can't be read ({error.strerror or error})"
    return "is a link, which is not followed" if isinstance(read, Link) else read


def _way(path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The links on the way from the absolute `path` to what it leads to, each where its entry sits,
    and the names that way reaches it by: `path`, then what it is after each link is replaced by
    where it points. At most `MOST_LINKS` links, so a loop ends."""
    name = str(path)
    links: list[str] = []
    spellings = [name]
    for _ in range(MOST_LINKS):
        parts = Path(name).parts
        for depth in range(2, len(parts) + 1):
            entry = Path(*parts[:depth])
            if not entry.is_symlink():
                continue
            try:
                target = os.readlink(entry)
            except OSError:  # gone since: what it leads to is judged by where the whole way ends
                return tuple(dict.fromkeys(links)), tuple(spellings)
            links.append(str(entry))
            name = os.path.normpath(os.path.join(entry.parent, target, *parts[depth:]))
            spellings.append(name)
            break
        else:
            break
    return tuple(dict.fromkeys(links)), tuple(spellings)
