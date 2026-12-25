"""The three limits, booted from the shipped layers: a reply's model steps, a python input's
seconds and a background sub-agent's seconds. A real loop, Python process, tools and sub-agents,
with no jail; only the model is a fake."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_cordis_plugin import LoopConfig
from bh_02.bootstrap import booted, layers, run
from cordis_helpers import Row, configured
from python_cordis_plugin import PythonProcessConfig
from subagents_cordis_plugin import AgentsConfig

_LOOPING = '[[plugin]]\nid = "model"\nuse = "bh_02.testing:looping_model"\n'
_REPL = '[[plugin]]\nid = "model"\nuse = "bh_02.testing:repl_model"\n'
_LETS_ALL = '[[plugin]]\nid = "approval"\nuse = "fragile:lets_all_rule"\n'
_GONE = '[[plugin]]\nid = "ui"\nuse = "fragile:gone_ui"\n'
_AGENTS = '[[plugin]]\nid = "agents"\ndisabled = false\n'
_YES = (True,) * 20

# Who answers a limit question, by the case: a yes to each, a no, or the ui of an app that ended.
_ANSWERS = pytest.mark.parametrize(
    ("answers", "extra"), [(_YES, ""), ((False,), ""), ((), _GONE)], ids=["yes", "no", "nobody"]
)


def _loop(steps: int) -> str:
    """The `loop` row with `max_steps`; a patch replaces a row's whole config, so it keeps `requires`."""
    return f'[[plugin]]\nid = "loop"\nconfig = {{ requires = ["python"], max_steps = {steps} }}\n'


def _python(seconds: float) -> str:
    return f'[[plugin]]\nid = "python"\nconfig = {{ seconds = {seconds} }}\n'


def _background(seconds: float) -> str:
    return _AGENTS + f"config = {{ background_seconds = {seconds} }}\n"


def _thinking(hold: float) -> str:
    return f'[[plugin]]\nid = "ui"\nuse = "fragile:thinking_ui"\nconfig = {{ hold = {hold} }}\n'


async def _said(composition: Callable[..., Path], layer: str, message: str, *answers: bool) -> str:
    """The reply to `message` under the shipped layers patched by `layer`, the person answering
    `answers` in turn (no once they run out)."""
    patch = composition(layer, one_reply=True)
    import fragile

    fragile.answers(*answers)
    fragile.SHOWN.clear()
    fragile.NOTES.clear()
    await run([*layers(), patch], [Row("chat", config={"prompt": message})])
    return str(fragile.shown())


def _asked() -> list[str]:
    import fragile

    return [str(question["name"]) for question in fragile.ASKED]


def _limits() -> list[Any]:
    import fragile

    return [question for question in fragile.ASKED if question["name"] == "limit"]


@pytest.mark.parametrize(
    ("patch", "steps", "seconds", "background"),
    [
        ("", 50, 600, 1800),
        (_loop(7), 7, 600, 1800),
        (_python(8), 50, 8, 1800),
        (_background(9), 50, 600, 9),
    ],
    ids=["shipped", "steps", "input", "background"],
)
async def test_the_shipped_layer_s_limits_and_a_patch_of_each(
    composition: Callable[..., Path], patch: str, steps: int, seconds: float, background: float
) -> None:
    quiet = '[[plugin]]\nid = "ui"\nuse = "fragile:silent_ui"\n'
    layer = composition(_AGENTS + quiet + _LOOPING + patch)
    async with booted([*layers(), layer], watch=None) as up:
        config = {name: up.loader.rows[name].entry.config for name in ("loop", "python", "agents")}
    assert configured(config["loop"], LoopConfig, "loop").max_steps == steps
    assert tuple(configured(config["loop"], LoopConfig, "loop").requires) == ("python",)
    assert configured(config["python"], PythonProcessConfig, "python").seconds == seconds
    assert configured(config["agents"], AgentsConfig, "agents").background_seconds == background


@_ANSWERS
async def test_the_step_limit_asked_about(
    composition: Callable[..., Path], answers: tuple[bool, ...], extra: str
) -> None:
    code = "n = globals().get('n', 0) + 1\nprint('stop' if n == 8 else n)"
    out = await _said(composition, _LOOPING + _LETS_ALL + _loop(3) + extra, code, *answers)
    import fragile

    if answers and answers[0]:
        assert _asked() == ["limit", "limit"] and "stopped after 8 inputs" in out
    else:
        assert _asked() == ["limit"] and "stopped after" not in out
        assert fragile.NOTES[-1:] == [
            "the reply stopped at its step limit of 3 model steps: it was not allowed to go on"
        ]


async def test_a_step_limit_of_0_is_never_asked_about(composition: Callable[..., Path]) -> None:
    code = "n = globals().get('n', 0) + 1\nprint('stop' if n == 55 else n)"
    out = await _said(composition, _LOOPING + _LETS_ALL + _loop(0), code)
    assert "stopped after 55 inputs" in out and _asked() == []


@_ANSWERS
async def test_an_input_s_time_limit_asked_about(
    composition: Callable[..., Path], answers: tuple[bool, ...], extra: str
) -> None:
    yes = bool(answers and answers[0])
    code = f"import time\nprint('before', flush=True)\ntime.sleep({3 if yes else 60})\nprint('after')"
    out = await _said(composition, _REPL + _LETS_ALL + _python(1.5) + extra, code, *answers)
    assert _limits() and _limits()[0]["input"] == {"seconds": 1.5, "tool": "python"}
    if yes:
        assert "after" in out and "time limit" not in out
    elif not extra:
        assert "before" in out and "reached its time limit of 1.5 seconds" in out


async def test_an_input_s_time_limit_of_0_is_never_asked_about(composition: Callable[..., Path]) -> None:
    code = "import time\ntime.sleep(1)\nprint('after')"
    out = await _said(composition, _REPL + _LETS_ALL + _python(0), code)
    assert "after" in out and _asked() == []


def _child(seconds: float) -> str:
    """A parent's input that starts a background sub-agent sleeping `seconds`, and waits for it."""
    prompt = f"import time\ntime.sleep({seconds})\nprint('after')"
    return (
        f"tools.agent(prompt={prompt!r}, type='general', background=True)\n"
        "print(tools.agent_wait(names=['general-1']))"
    )


@_ANSWERS
async def test_a_background_sub_agent_s_time_limit_asked_about(
    composition: Callable[..., Path], answers: tuple[bool, ...], extra: str
) -> None:
    yes = bool(answers and answers[0])
    layer = _REPL + _LETS_ALL + _background(1.5) + extra
    out = await _said(composition, layer, _child(3 if yes else 60), *answers)
    assert _limits() and _limits()[0]["agent"] == {"name": "general-1", "type": "general"}
    if yes:
        assert "Report from agent general-1" in out and "time limit" not in out
    elif not extra:
        assert "Its time limit, 1.5 seconds, ended it" in out


async def test_a_background_time_limit_of_0_is_never_asked_about(composition: Callable[..., Path]) -> None:
    out = await _said(composition, _REPL + _LETS_ALL + _background(0), _child(1))
    assert "Report from agent general-1" in out and _asked() == []


@pytest.mark.parametrize(
    ("seconds", "more", "message", "asked"),
    [
        (2, "", "print('ran')", ["python"]),
        (
            5,
            '[[plugin]]\nid = "echo"\nuse = "fragile:echo_tool"\n',
            "print(tools.echo(text='x'))",
            ["python", "echo"],
        ),
        (12, _AGENTS, "print(tools.agent(prompt='print(1)', type='general'))", ["python", "agent", "python"]),
    ],
    ids=["an input's own approval", "a call the input makes", "a foreground sub-agent's"],
)
async def test_a_question_left_open_past_a_time_limit_is_not_counted_against_it(
    composition: Callable[..., Path], seconds: int, more: str, message: str, asked: list[str]
) -> None:
    """Unjailed, so each is asked, and the person takes longer than the input's limit over each."""
    layer = _REPL + _python(seconds) + more + _thinking(seconds + 1)
    await _said(composition, layer, message)
    assert _asked() == asked and _limits() == []


async def test_a_background_sub_agent_s_questions_are_not_counted_against_its_time(
    composition: Callable[..., Path],
) -> None:
    layer = _REPL + _background(8) + _thinking(9)
    out = await _said(composition, layer, _child(0))
    assert _limits() == [] and "Report from agent general-1" in out and "time limit" not in out


async def test_with_no_jail_the_step_limit_still_reaches_the_person(
    composition: Callable[..., Path],
) -> None:
    """The shipped approval rule, unjailed, asks about each input; the limit question comes too."""
    await _said(composition, _LOOPING + _loop(3), "print('again')", True, True, True, False)
    assert _asked() == ["python", "python", "python", "limit"]
