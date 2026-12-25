"""The limits on a reply, booted from the shipped layers: a real loop, Python process and tools,
with no jail; only the model is a fake that never stops asking for calls on its own."""

from collections.abc import Callable
from pathlib import Path

from bh_02.bootstrap import layers, run
from cordis_helpers import Row

_LOOPING = (
    '[[plugin]]\nid = "model"\nuse = "bh_02.testing:looping_model"\n'
    '[[plugin]]\nid = "loop"\nconfig = { requires = ["python"], max_steps = 3 }\n'
)


async def test_a_reply_that_would_not_end_asks_at_its_step_limit_and_stops_on_a_no(
    composition: Callable[..., Path],
) -> None:
    patch = composition(_LOOPING, one_reply=True)
    import fragile

    fragile.answers(True, True, True, False)  # three inputs run, then no more steps
    await run([*layers(), patch], [Row("chat", config={"prompt": "print('again')"})])
    assert [question["name"] for question in fragile.ASKED] == ["python", "python", "python", "limit"]
    assert fragile.NOTES[-1] == (
        "the reply stopped at its step limit of 3 model steps: it was not allowed to go on"
    )
