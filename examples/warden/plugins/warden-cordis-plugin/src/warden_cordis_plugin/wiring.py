"""The rows: the registry every managed process registers into, and one contributor per process."""

from collections.abc import AsyncIterator

from cordis import Context, Inverse, component
from cordis_helpers import configured, require
from warden_cordis_plugin.process import ProcessConfig, managed_process
from warden_cordis_plugin.registry import Processes
from warden_keys import PROCESSES

__all__ = ["PROCESSES", "registry", "supervised"]


@component(provide=(PROCESSES,))
def registry(ctx: Context, config: object) -> None:
    """Fills the `processes` row: `use = "warden:registry"`. Everything else registers into it."""
    ctx.set(PROCESSES, Processes())


@component(inject=(PROCESSES,))
async def supervised(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """A managed process, registered under `config.name`: `use = "warden:supervised"`.

    Depends on the registry, not on any other managed process row: adding, removing or
    reconfiguring one process never reloads another.
    """
    settings = configured(config, ProcessConfig, "warden:supervised")
    processes = require(ctx[PROCESSES], Processes, "warden:supervised: processes")
    running = managed_process(settings.command)
    process = await running.__aenter__()

    async def terminate() -> None:
        await running.__aexit__(None, None, None)

    yield terminate
    yield processes.register(settings.name, process)
