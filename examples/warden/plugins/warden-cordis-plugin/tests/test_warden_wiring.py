"""The rows: one driven by hand, and each brought up in a real runtime to read what it did."""

from cordis import Context, Fiber, Runtime, component
from cordis.testing import drive
from warden_cordis_plugin import PROCESSES, Processes, registry, supervised


async def test_the_registry_row_binds_one_processes_value_and_runs_nothing() -> None:
    driven = await drive(registry)
    assert driven.raised is None
    assert not driven.used

    runtime = Runtime()
    runtime.root.use(registry)
    await runtime.settle()
    processes = runtime.root.get(PROCESSES)
    assert isinstance(processes, Processes)
    assert processes.names == []
    await runtime.shutdown()


async def test_a_supervised_row_enters_the_process_then_registers_it_under_its_name() -> None:
    processes = Processes()

    @component(provide=(PROCESSES,))
    def given(ctx: Context, config: object) -> None:
        ctx.set(PROCESSES, processes)

    runtime = Runtime()
    runtime.root.use(given)
    row = runtime.root.use(supervised, {"name": "web", "command": ["sleep", "5"]})
    assert isinstance(row, Fiber)
    await runtime.settle()
    assert row.outcome is None
    assert processes.names == ["web"]
    row.retire()
    await row
    assert processes.names == []
    await runtime.shutdown()
