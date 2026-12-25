"""`Composition`: the layer files a program runs from, listed, explained, restarted and watched."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from cordis import Context, FiberState, Inverse, Key, Runtime, component
from cordis_helpers import (
    Composition,
    Job,
    LifecycleEvent,
    Row,
    Watched,
    lost,
    mounted,
    perform,
    providing,
    unsatisfiable,
    while_up,
)

DB: Key[str] = Key("db")
NET: Key[str] = Key("net")
CACHE: Key[str] = Key("cache")

SEEN: Key[list[str]] = Key("seen")


@component(inject=(SEEN,), provide=(DB,))
def store(ctx: Context, config: object) -> None:
    ctx[SEEN].append("store")
    ctx.set(DB, config if isinstance(config, str) else "postgres")


@component(inject=(SEEN,), provide=(CACHE,))
def cache(ctx: Context, config: object) -> None:
    ctx[SEEN].append("cache")
    ctx.set(CACHE, "lru")


@component(inject=(SEEN, DB, CACHE))
def reader(ctx: Context, config: object) -> None:
    ctx[SEEN].append(f"reader {ctx[DB]}")


@component(inject=(NET,))
def remote(ctx: Context, config: object) -> None:
    pass


@component()
def working(ctx: Context, config: object) -> Iterator[Inverse]:
    async def dies() -> None:
        raise LookupError("gone")

    yield while_up(dies(), lost(ctx))


def _leaving(seen: list[str], name: str, takes: float) -> Inverse:
    async def leave() -> None:
        await asyncio.sleep(takes)
        seen.append(f"{name} down")

    return leave


@component(inject=(SEEN,), provide=(DB,))
def quick(ctx: Context, config: object) -> Iterator[Inverse]:
    ctx[SEEN].append("quick up")
    ctx.set(DB, "quick")
    yield _leaving(ctx[SEEN], "quick", 0)


@component(inject=(SEEN,))
def lingering(ctx: Context, config: object) -> Iterator[Inverse]:
    ctx[SEEN].append("lingering up")
    yield _leaving(ctx[SEEN], "lingering", 0.1)


@component(inject=(SEEN,), provide=(CACHE,))
async def slow(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    ctx[SEEN].append("slow up")
    ctx.set(CACHE, "slow")
    ctx.use(lingering)  # a row beneath a restarted one is down before any row comes back, too
    yield _leaving(ctx[SEEN], "slow", 0.05)


@component(inject=(SEEN, DB, CACHE))
def both(ctx: Context, config: object) -> Iterator[Inverse]:
    ctx[SEEN].append("both up")
    yield _leaving(ctx[SEEN], "both", 0)


def _layer(path: Path, **rows: str) -> Path:
    path.write_text("".join(f'[[plugin]]\nid = "{rid}"\nuse = "{use}"\n\n' for rid, use in rows.items()))
    return path


def _use(name: str) -> str:
    return f"{__name__}:{name}"


def _noting(rt: Runtime) -> list[str]:
    """What the rows of this module note as they are set up, on a runtime that has their list."""
    seen: list[str] = []
    mounted(rt.root, providing(SEEN, seen))
    return seen


async def _up(rt: Runtime, composition: Composition) -> None:
    await composition.reload()
    await rt.settle()


async def test_the_rows_of_the_layers_run_and_are_listed_with_their_states(tmp_path: Path) -> None:
    layer = _layer(
        tmp_path / "a.toml",
        db=_use("store"),
        cache=_use("cache"),
        reader=_use("reader"),
        remote=_use("remote"),
        missing=_use("nothing"),
        off=_use("store"),
    )
    rt = Runtime()
    _noting(rt)
    composition = Composition(rt, [layer], [Row("off", disabled=True)])
    assert composition.status() == {} and composition.rows == {}
    await _up(rt, composition)
    status = composition.status()
    assert status.pop("missing").startswith("unresolved: LookupError: ")
    assert status == {
        "db": "active",
        "cache": "active",
        "reader": "active",
        "remote": "inactive",
        "off": "disabled",
    }
    assert [e.id for e in composition.entries()] == ["db", "cache", "reader", "remote", "missing", "off"]
    assert composition.rows["db"].entry.url == _use("store")
    assert composition.unsatisfiable(provided=(SEEN,)) == {"remote": ["net"]}
    assert composition.unsatisfiable(provided=(SEEN, NET)) == {}


async def test_explain_says_what_a_row_binds_waits_on_and_raised(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", db=_use("store"), remote=_use("remote"), missing=_use("nothing"))
    rt = Runtime()
    _noting(rt)
    composition = Composition(rt, [layer], [Row("off", use=_use("store"), disabled=True)])
    await _up(rt, composition)
    assert composition.explain("db").endswith(": active\n  binds: db")
    assert composition.explain("remote").endswith(": inactive\n  waiting on: net")
    assert ": failed\n  error: Unresolved(" in composition.explain("missing")
    assert composition.explain("off") == "off: disabled"
    assert composition.explain("nope") == "nope: no such row; the rows are db, missing, off, remote"


async def test_restarting_rows_mounts_them_afresh_and_their_dependent_reloads_once(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", db=_use("store"), cache=_use("cache"), reader=_use("reader"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer], [Row("off", use=_use("store"), disabled=True)])
    await _up(rt, composition)
    seen.clear()
    await composition.restart("db", "cache", "off")
    await rt.settle()
    assert sorted(seen) == ["cache", "reader postgres", "store"]
    with pytest.raises(LookupError, match="no row 'nope' to restart; the rows are cache, db, off, reader"):
        await composition.restart("nope")


async def test_rows_restarted_together_are_all_down_before_any_comes_back(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", db=_use("quick"), cache=_use("slow"), both=_use("both"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    seen.clear()
    await composition.restart("db", "cache")
    await composition.settle()
    downs, ups = seen[:4], seen[4:]
    assert sorted(downs) == ["both down", "lingering down", "quick down", "slow down"], seen
    assert sorted(ups) == ["both up", "lingering up", "quick up", "slow up"], seen


async def test_settle_waits_for_a_restart_still_being_issued(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", db=_use("store"), cache=_use("cache"), reader=_use("reader"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    seen.clear()
    restart = asyncio.create_task(composition.restart("db", "cache"))
    await asyncio.sleep(0)  # the restart is under way, with nothing back up yet
    await composition.settle()
    assert sorted(seen) == ["cache", "reader postgres", "store"]
    assert set(composition.status().values()) == {"active"}
    await restart


async def test_a_reload_replaces_only_what_changed_and_the_watch_does_it(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", db=_use("store"), cache=_use("cache"), reader=_use("reader"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    seen.clear()
    said: list[str] = []
    watching = asyncio.create_task(composition.watch(said.append, every=0.01))
    try:
        layer.write_text("[[plugin]\n")  # a change that cannot be read is reported, and survived
        async with asyncio.timeout(5):
            while not said:
                await asyncio.sleep(0.01)
        assert said[0].startswith("reload failed: ")
        _layer(layer, db=_use("store"), cache=_use("cache"))
        async with asyncio.timeout(5):
            while "reader" in composition.status():
                await asyncio.sleep(0.01)
        await rt.settle()
        assert composition.status() == {"db": "active", "cache": "active"} and seen == []
    finally:
        watching.cancel()


async def test_the_watch_survives_a_layer_that_goes_as_it_is_looked_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor that writes by replacing the file can take it away between any two looks."""
    layer = _layer(tmp_path / "a.toml", db=_use("store"), cache=_use("cache"))
    rt = Runtime()
    _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    stat, going = Path.stat, [layer]

    def vanishing(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path in going:
            going.remove(path)
            raise FileNotFoundError(path)
        return stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", vanishing)
    watching = asyncio.create_task(composition.watch(lambda message: None, every=0.01))
    try:
        async with asyncio.timeout(5):
            while going:
                await asyncio.sleep(0.01)
        _layer(layer, db=_use("store"))
        async with asyncio.timeout(5):
            while "cache" in composition.status():
                assert not watching.done(), watching.exception()
                await asyncio.sleep(0.01)
    finally:
        watching.cancel()


async def test_under_a_watched_runtime_events_and_status_name_rows_by_id(tmp_path: Path) -> None:
    layer = _layer(tmp_path / "a.toml", grades=_use("working"))
    rt = Watched()
    events: list[LifecycleEvent] = []
    rt.lifecycle.add(events.append)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    await asyncio.sleep(0.01)
    assert [(e.kind, e.fiber) for e in events] == [
        ("reload", "grades"),
        ("active", "grades"),
        ("work-failed", "grades"),
    ]
    assert composition.status() == {"grades": "active, work failed: LookupError('gone')"}
    assert ", work failed\n  error: LookupError('gone')" in composition.explain("grades")
    events.clear()
    await composition.restart("grades")
    await rt.settle()
    assert {e.fiber for e in events} == {"grades"}


async def test_a_host_publishes_the_composition_as_its_loader(tmp_path: Path) -> None:
    loader: Key[Composition] = Key("loader")
    listed: list[list[str]] = []

    @component(inject=(loader,))
    def rows(ctx: Context, config: None) -> None:
        listed.append([e.id for e in ctx[loader].entries()])

    rt = Runtime()
    _noting(rt)
    composition = Composition(rt, [_layer(tmp_path / "a.toml", db=_use("store"))])
    mounted(rt.root, providing(loader, composition))
    mounted(rt.root, rows)
    await _up(rt, composition)
    assert listed == [["db"]]


def test_unsatisfiable_follows_what_an_unsatisfiable_row_would_have_provided() -> None:
    @component(inject=(NET,), provide=(DB,))
    def upstream(ctx: Context, config: None) -> None:
        pass

    assert unsatisfiable({"a": upstream, "b": reader, "c": cache}, provided=(SEEN,)) == {
        "a": ["net"],
        "b": ["db"],
    }


@component(inject=(NET,), provide=(CACHE,))
def wants_net_offers_cache(ctx: Context, config: None) -> None:
    ctx.set(CACHE, "from the cycle")


@component(inject=(CACHE,), provide=(NET,))
def wants_cache_offers_net(ctx: Context, config: None) -> None:
    ctx.set(NET, "from the cycle")


async def test_unsatisfiable_names_the_rows_of_a_dependency_cycle() -> None:
    """Two rows that each wait on the other never start (paper 6.5): each is named with what it
    lacks, as a row is that nothing provides for. Something outside the cycle providing one of
    its keys breaks it."""
    rows = {"a": wants_net_offers_cache, "b": wants_cache_offers_net}
    rt = Runtime()
    up = [mounted(rt.root, made) for made in rows.values()]
    await rt.settle()
    assert [row.state for row in up] == [FiberState.INACTIVE, FiberState.INACTIVE]
    assert unsatisfiable(rows) == {"a": ["net"], "b": ["cache"]}
    assert unsatisfiable(rows, provided=(NET,)) == {}
    await rt.shutdown()


def test_a_row_that_waits_on_its_own_provision_is_unsatisfiable() -> None:
    @component(inject=(DB,), provide=(DB,))
    def selfish(ctx: Context, config: None) -> None:
        pass

    assert unsatisfiable({"a": selfish}) == {"a": ["db"]}


JOBS: Key[asyncio.Queue[Job]] = Key("jobs")


@component(inject=(SEEN, DB), provide=(JOBS,))
def queueing(ctx: Context, config: object) -> Iterator[Inverse]:
    """A row with a queue of its own work, as bh-02's `jobs` row has."""
    jobs: asyncio.Queue[Job] = asyncio.Queue()
    ctx[SEEN].append("queueing up")
    yield while_up(perform(jobs, lambda why: None), lost(ctx))
    ctx.set(JOBS, jobs)


@pytest.mark.parametrize("row", ["jobs", "db"])
async def test_a_restart_that_takes_down_the_work_that_asked_for_it_runs_to_its_end(
    tmp_path: Path, row: str
) -> None:
    """A restart queued in a row's own work may name that row, or one it depends on: unloading
    it cancels the work the restart was called from, and the rows still come back."""
    layer = _layer(tmp_path / "a.toml", db=_use("store"), jobs=_use("queueing"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    seen.clear()
    jobs = rt.root.get(JOBS)
    assert jobs is not None
    jobs.put_nowait(lambda: composition.restart(row))
    async with asyncio.timeout(5):
        await asyncio.sleep(0.05)
        await composition.settle()
    assert composition.status() == {"db": "active", "jobs": "active"}
    assert "queueing up" in seen
    assert rt.root.get(JOBS) is not jobs
    await rt.shutdown()


async def test_a_closed_composition_mounts_nothing_more_for_a_restart_in_flight(tmp_path: Path) -> None:
    """A host that is leaving closes the composition before it shuts the runtime down: a restart
    still taking rows down stops there, rather than put them back into a program that is over."""
    layer = _layer(tmp_path / "a.toml", db=_use("quick"), cache=_use("slow"), both=_use("both"))
    rt = Runtime()
    seen = _noting(rt)
    composition = Composition(rt, [layer])
    await _up(rt, composition)
    seen.clear()
    restart = asyncio.create_task(composition.restart("db", "cache"))
    await asyncio.sleep(0.02)  # under way: the slow row is still on its way down
    await composition.close()
    await rt.shutdown()
    await asyncio.wait((restart,))
    assert [said for said in seen if said.endswith(" up")] == [], seen
    with pytest.raises(RuntimeError, match="closed"):
        await composition.restart("db")
