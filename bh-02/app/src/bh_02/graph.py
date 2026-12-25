"""What `bh-02 graph` prints: the composition as text, from what each composed row's component
declares (`inject`, `provide`), as the shell reads it (`bootstrap.graphed`). Pure text from plain
values.

A key a component only reads with `ctx.get` is not declared, so it is not shown (it reloads
nothing), and neither are the rows a row mounts itself (a sub-agent's).
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

__all__ = ["Declared", "rendered"]


class _Key(Protocol):
    """A key a component declares: shown by name, and told apart as the key it is."""

    @property
    def name(self) -> str: ...


@dataclass(frozen=True, slots=True)
class Declared:
    """One composed row and what its component declares. A disabled row, and one whose `use` names
    nothing (`unresolved` says why), declares nothing."""

    id: str
    use: str
    disabled: bool = False
    provides: frozenset[_Key] = frozenset()
    injects: frozenset[_Key] = frozenset()
    unresolved: str | None = None


def rendered(
    rows: Sequence[Declared], shell: Collection[_Key], stuck: Mapping[str, Sequence[str]]
) -> list[str]:
    """The lines for `rows`, in their order: each row's `id  use`, and under it what it provides,
    what it injects and from which row (`shell`: the keys the host publishes itself), and the rows
    that reload when it restarts. What would keep a row from starting is said last: `stuck`, each
    row that can never start with the keys it lacks, and a key two rows provide."""
    providers = _providers(rows)
    lines: list[str] = []
    for row in rows:
        lines.append(f"{row.id}  {row.use}" + ("  (disabled)" if row.disabled else ""))
        if row.unresolved is not None:
            lines.append(f"  unresolved: {row.unresolved}")
        elif not row.disabled:
            injects = [
                f"{key.name} ({_source(key, providers, shell)})"
                for key in sorted(row.injects, key=lambda key: key.name)
            ]
            lines.append(f"  provides: {_listed(sorted(key.name for key in row.provides))}")
            lines.append(f"  injects:  {_listed(injects)}")
            lines.append(f"  restarting it also reloads: {_listed(_reloaded(row, rows))}")
    lines += [
        f"{rid} needs {', '.join(missing)}; no row that can start provides it"
        for rid, missing in stuck.items()
    ]
    lines += [
        f"`{key.name}` is provided by {' and '.join(ids)}; only one of them can start"
        for key, ids in providers.items()
        if len(ids) > 1
    ]
    return lines


def _providers(rows: Sequence[Declared]) -> dict[_Key, list[str]]:
    """Each provided key to the rows that provide it."""
    providers: dict[_Key, list[str]] = {}
    for row in rows:
        for key in row.provides:
            providers.setdefault(key, []).append(row.id)
    return providers


def _source(key: _Key, providers: Mapping[_Key, Sequence[str]], shell: Collection[_Key]) -> str:
    """Where an injected key comes from."""
    if ids := providers.get(key):
        return f"from {' and '.join(ids)}"
    return "from the shell" if key in shell else "no row provides it"


def _reloaded(restarted: Declared, rows: Sequence[Declared]) -> list[str]:
    """The rows that reload when `restarted` does, in the rows' order: those that inject a key it
    provides, those that inject a key one of them provides, and so on."""
    gone = set(restarted.provides)
    reached = {restarted.id}
    while more := [row for row in rows if row.id not in reached and gone & row.injects]:
        for row in more:
            reached.add(row.id)
            gone |= row.provides
    return [row.id for row in rows if row.id in reached and row.id != restarted.id]


def _listed(names: Sequence[str]) -> str:
    return ", ".join(names) or "-"
