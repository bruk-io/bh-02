"""`bh-02 run` over the shipped composition, with fake models and no credential: what it refuses with
nobody at the keyboard, what `--allow-all` lets run, what it writes where, and how it exits."""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from bh_02 import main
from cordis_helpers import read_layer

_SCRIPT = Path(sys.executable).parent / "bh-02"
_NOBODY = "this run has nobody to ask"

# Fakes the layers below name as `headless_fakes:<component>`, written beside the project.
_FAKES = '''
import asyncio
from pathlib import Path

from bh_02_keys import APPROVAL, MODEL, RUNNER
from cordis import Context, component
from runner_cordis_plugin import Runner, Unjailed

HERE = Path(__file__).parent


class _Confined(Runner):
    """An unjailed runner that says it confines what it starts."""

    def report(self):
        return {"fs_write": "enforced", "network": "enforced"}


@component(provide=(RUNNER,))
def confined_runner(ctx: Context, config: object) -> None:
    ctx.set(RUNNER, _Confined(Unjailed()))


class _HarnessUnasked:
    """bh-02's own tools run unasked (a sub-agent starts), and nothing else does."""

    confined = False

    def unasked(self, question):
        return question.get("runs") == "harness"


@component(provide=(APPROVAL,))
def harness_unasked(ctx: Context, config: object) -> None:
    ctx.set(APPROVAL, _HarnessUnasked())


class _Down(Exception):
    kind = "overloaded"
    message = "the fake model is down"


class _Failing:
    async def complete(self, messages, tools):
        raise _Down()
        yield


class _Truncated:
    async def complete(self, messages, tools):
        yield {"type": "text", "text": "half an ans"}
        yield {"type": "stop", "reason": "max_tokens"}


class _Background:
    """The parent starts a sub-agent in the background and answers without waiting for it; the
    sub-agent's input takes a while."""

    async def complete(self, messages, tools):
        child = "You are a sub-agent" in str(messages[0].get("content", ""))
        if messages[-1].get("role") == "tool":
            yield {"type": "text", "text": "child done" if child else "started it"}
            yield {"type": "stop", "reason": "end_turn"}
            return
        if child:
            code = "import time; time.sleep(2); open('late', 'w').write('x')"
            yield {"type": "tool_call", "id": "c1", "name": "python", "input": {"code": code}}
        else:
            asked = {"prompt": "go", "type": "general", "background": True}
            yield {"type": "tool_call", "id": "p1", "name": "agent", "input": asked}
        yield {"type": "stop", "reason": "tool_use"}


class _Restarting:
    """Changes the loop row's config while its reply runs, which restarts the loop and the chat."""

    async def complete(self, messages, tools):
        with (HERE / "asked.txt").open("a") as asked:
            asked.write("asked\\n")
        with (HERE / "restart.toml").open("a") as layer:
            layer.write('\\n[[plugin]]\\nid = "loop"\\nconfig = { requires = [] }\\n')
        await asyncio.sleep(30)
        yield {"type": "stop", "reason": "end_turn"}


class _Hanging:
    """One input, then a step that never ends, so a signal finds the run part-way."""

    async def complete(self, messages, tools):
        if messages[-1].get("role") == "tool":
            (HERE / "hanging").touch()
            await asyncio.sleep(120)
        yield {"type": "tool_call", "id": "h1", "name": "python", "input": {"code": "1"}}
        yield {"type": "stop", "reason": "tool_use"}


@component(provide=(MODEL,))
def failing(ctx: Context, config: object) -> None:
    ctx.set(MODEL, _Failing())


@component(provide=(MODEL,))
def truncated(ctx: Context, config: object) -> None:
    ctx.set(MODEL, _Truncated())


@component(provide=(MODEL,))
def background(ctx: Context, config: object) -> None:
    ctx.set(MODEL, _Background())


@component(provide=(MODEL,))
def restarting(ctx: Context, config: object) -> None:
    ctx.set(MODEL, _Restarting())


@component(provide=(MODEL,))
def hanging(ctx: Context, config: object) -> None:
    ctx.set(MODEL, _Hanging())
'''

# The default model echoes; `inputs` makes each message a python input; `agents` hands each message
# to a sub-agent.
_MODELS = """
default = "fake/echo"

[fake]
provider = "bh_02.testing:echo_provider"
[fake.models.echo]
id = "echo"

[inputs]
provider = "bh_02.testing:repl_provider"
[inputs.models.repl]
id = "repl"

[agents]
provider = "bh_02.testing:delegating_provider"
[agents.models.d]
id = "d"
"""


class Project:
    """A project directory with a home, a config and a state directory of its own, and `bh-02`."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.work = root / "work"
        self.fakes = root / "fakes"
        self.sessions = root / "state" / "bh-02" / "sessions"

    def patch(self, name: str, text: str) -> str:
        """A layer file for `--patch`."""
        path = self.fakes / f"{name}.toml"
        path.write_text(text)
        return str(path)

    def fake(self, row: str, component: str) -> str:
        """A patch putting the fake `component` in the row `row`."""
        return self.patch(component, f'[[plugin]]\nid = "{row}"\nuse = "headless_fakes:{component}"\n')

    def run(self, *args: str) -> Result:
        return CliRunner().invoke(main, list(args))

    def session(self) -> Path:
        (only,) = self.sessions.iterdir()
        return only


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    made = Project(tmp_path)
    for directory in (made.work, made.fakes, tmp_path / "home", tmp_path / "config" / "bh-02"):
        directory.mkdir(parents=True)
    (tmp_path / "config" / "bh-02" / "models.toml").write_text(_MODELS)
    (made.fakes / "headless_fakes.py").write_text(_FAKES)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PYTHONPATH", str(made.fakes))  # for the tests that launch the script
    monkeypatch.chdir(made.work)
    monkeypatch.syspath_prepend(str(made.fakes))
    yield made
    sys.modules.pop("headless_fakes", None)


@pytest.mark.parametrize("task", ["!touch made", "/clear"])
def test_a_task_that_looks_like_a_command_is_the_model_s(project: Project, task: str) -> None:
    result = project.run("--no-jail", "run", task)

    assert result.exit_code == 0, result.stderr
    assert result.stdout == f"[echo] echo: {task.upper()} (message 1)\n"
    assert not (project.work / "made").exists()


_WRITE = "open('made', 'w').write('x')"


def test_without_the_flag_an_input_is_refused_and_listed(project: Project) -> None:
    result = project.run("--no-jail", "--model", "inputs/repl", "run", _WRITE)

    assert result.exit_code == 0, result.stderr
    assert result.stdout.startswith(f"the input said: denied: {_NOBODY}")
    assert f"refused, since {_NOBODY}:\n- Run this python code (1 line)?" in result.stderr
    assert not (project.work / "made").exists()


def test_with_allow_all_an_input_runs(project: Project) -> None:
    result = project.run("--no-jail", "--model", "inputs/repl", "run", "--allow-all", _WRITE)

    assert result.exit_code == 0, result.stderr
    assert (project.work / "made").read_text() == "x"
    assert "refused" not in result.stderr


@pytest.mark.parametrize("allow", [(), ("--allow-all",)], ids=["refused", "allowed"])
def test_an_extension_loads_only_with_the_flag(project: Project, allow: tuple[str, ...]) -> None:
    plugins = project.work / ".bh-02" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / "todo.py").write_text(
        "from cordis import component\n\n\n@component()\ndef todo(ctx, config: object) -> None:\n    pass\n"
    )

    result = project.run("--no-jail", "run", *allow, "hi")

    assert result.exit_code == 0, result.stderr
    error = str(json.loads((plugins / "status.json").read_text())["todo"].get("error") or "")
    if allow:
        assert not error and "refused" not in result.stderr
    else:
        assert error == f"{_NOBODY} and did not allow loading it"
        listed = result.stderr.partition(f"refused, since {_NOBODY}:")[2]
        assert "todo" in listed, result.stderr


@pytest.mark.parametrize("allow", [(), ("--allow-all",)], ids=["refused", "allowed"])
def test_a_sub_agent_s_call_runs_only_with_the_flag_and_is_listed_as_its_own(
    project: Project, allow: tuple[str, ...]
) -> None:
    patch = project.fake("approval", "harness_unasked")

    result = project.run("--no-jail", "--patch", patch, "--model", "agents/d", "run", *allow, f"run {_WRITE}")

    assert result.exit_code == 0, result.stderr
    assert (project.work / "made").exists() == bool(allow)
    listed = "(asked by agent general-1 (general))"
    assert (listed in result.stderr) == (not allow), result.stderr


@pytest.mark.parametrize("allow", [(), ("--allow-all",)], ids=["refused", "allowed"])
def test_a_start_past_the_session_s_budget_happens_only_with_the_flag(
    project: Project, allow: tuple[str, ...]
) -> None:
    budget = project.patch("budget", '[[plugin]]\nid = "agents"\nconfig = { session_agents = 0 }\n')
    approval = project.fake("approval", "harness_unasked")

    result = project.run(
        "--no-jail", "--patch", budget, "--patch", approval, "--model", "agents/d", "run", *allow, "hi"
    )

    assert result.exit_code == 0, result.stderr
    assert ("report: HI" in result.stdout) == bool(allow), result.stdout
    assert ("refused, since" in result.stderr) == (not allow), result.stderr


def test_with_a_confined_runner_an_input_runs_unasked_without_the_flag(project: Project) -> None:
    patch = project.fake("runner", "confined_runner")

    result = project.run("--patch", patch, "--model", "inputs/repl", "run", _WRITE)

    assert result.exit_code == 0, result.stderr
    assert (project.work / "made").exists()
    assert "refused" not in result.stderr


def test_a_patch_s_ui_config_does_not_turn_the_allowance_on(project: Project) -> None:
    patch = project.patch("allow", '[[plugin]]\nid = "ui"\nconfig = { allow = true }\n')

    result = project.run("--no-jail", "--patch", patch, "--model", "inputs/repl", "run", _WRITE)

    assert result.exit_code == 0, result.stderr
    assert not (project.work / "made").exists()
    assert f"refused, since {_NOBODY}" in result.stderr


def test_the_allowance_is_not_saved_so_a_resume_without_the_flag_refuses(project: Project) -> None:
    first = project.run("--no-jail", "--model", "inputs/repl", "run", "--allow-all", _WRITE)
    assert first.exit_code == 0, first.stderr
    session = project.session()
    configs = [row.config or {} for row in read_layer(session / "session.toml")]
    assert configs and not any(key.startswith("allow") for config in configs for key in config)
    assert not any(key.startswith("allow") for key in json.loads((session / "meta.json").read_text()))

    again = project.run("--resume", "run", "open('again', 'w').write('x')")

    assert again.exit_code == 0, again.stderr
    assert not (project.work / "again").exists()
    assert f"refused, since {_NOBODY}" in again.stderr
    assert len(list(project.sessions.iterdir())) == 1  # the same session


@pytest.mark.parametrize("component", ["failing", "truncated"])
def test_a_reply_that_is_not_an_answer_exits_non_zero_with_nothing_on_standard_output(
    project: Project, component: str
) -> None:
    result = project.run("--no-jail", "--patch", project.fake("model", component), "run", "hi")

    assert result.exit_code == 1, result.stderr
    assert result.stdout == ""
    assert "error: the run got no answer" in result.stderr


def test_with_no_usable_model_the_run_exits_non_zero_with_nothing_on_standard_output(
    project: Project,
) -> None:
    (project.root / "config" / "bh-02" / "models.toml").unlink()

    result = project.run("--no-jail", "run", "hi")

    assert result.exit_code == 1, result.stderr
    assert result.stdout == ""
    assert "models.toml" in result.stderr


def test_the_task_is_sent_once_when_the_chat_row_restarts_during_the_run(project: Project) -> None:
    patch = project.fake("model", "restarting")
    Path(patch).rename(project.fakes / "restart.toml")

    result = project.run("--no-jail", "--patch", str(project.fakes / "restart.toml"), "run", "hi")

    assert (project.fakes / "asked.txt").read_text() == "asked\n"
    assert result.exit_code == 1, result.stderr
    assert result.stdout == ""


def test_a_headless_run_is_a_session_like_any_other(project: Project) -> None:
    result = project.run("--no-jail", "run", "hi there")
    assert result.exit_code == 0, result.stderr
    session = project.session()
    assert session.name in result.stderr and "--resume" in result.stderr  # the closing line

    listed = project.run("sessions")
    assert session.name in listed.stdout

    kept = [json.loads(line) for line in (session / "events.jsonl").read_text().splitlines()]
    said = [(entry["type"], entry.get("text")) for entry in kept]
    assert ("user", "hi there") in said
    assert any(kind == "text" and "HI THERE" in str(text) for kind, text in said), said

    shown = project.run("trajectory")
    assert shown.exit_code == 0 and "reply 1" in shown.stdout and "hi there" in shown.stdout, shown.output


def test_a_background_sub_agent_has_finished_when_the_command_returns(project: Project) -> None:
    patch = project.fake("model", "background")

    result = project.run("--no-jail", "--patch", patch, "run", "--allow-all", "hi")

    assert result.exit_code == 0, result.stderr
    assert result.stdout == "started it\n"
    assert (project.work / "late").read_text() == "x"
    (log,) = (project.session() / "agents").glob("*/events.jsonl")
    assert "agent_end" in log.read_text()


def test_trace_hears_a_headless_run(project: Project) -> None:
    trace = project.root / "trace.log"

    result = project.run("--no-jail", "--trace", str(trace), "run", "hi")

    assert result.exit_code == 0, result.stderr
    assert "active chat#" in trace.read_text()


def test_a_patch_that_turns_sub_agents_off_still_runs(project: Project) -> None:
    patch = project.patch(
        "no-agents",
        '[[plugin]]\nid = "agents"\ndisabled = true\n[[plugin]]\nid = "agents-status"\ndisabled = true\n',
    )

    result = project.run("--no-jail", "--patch", patch, "run", "hi")

    assert result.exit_code == 0, result.stderr
    assert "HI" in result.stdout


@pytest.mark.skipif(sys.platform != "darwin", reason="the confined runner refuses to start only on darwin")
def test_on_a_mac_a_run_without_no_jail_fails_and_leaves_no_session(project: Project) -> None:
    result = project.run("run", "hi")

    assert result.exit_code == 1, result.stderr
    assert result.stdout == ""
    assert "--no-jail" in result.stderr
    assert not list(project.sessions.iterdir())


@pytest.mark.real_launch
@pytest.mark.parametrize(("sent", "status"), [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_a_signal_unwinds_the_run_and_says_what_was_refused(
    project: Project, sent: signal.Signals, status: int
) -> None:
    patch = project.fake("model", "hanging")
    running = subprocess.Popen(
        [str(_SCRIPT), "--no-jail", "--patch", patch, "run", "hi"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=project.work,
        env=dict(os.environ),
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 90
        while not (project.fakes / "hanging").exists():
            assert running.poll() is None and time.monotonic() < deadline, "the run never got part-way"
            time.sleep(0.05)
        running.send_signal(sent)
        out, err = running.communicate(timeout=60)
    finally:
        if running.poll() is None:
            os.killpg(running.pid, signal.SIGKILL)
            running.communicate()

    assert running.returncode == status, err
    assert out == ""
    assert f"refused, since {_NOBODY}" in err
    assert project.session().name in err  # kept, and said
