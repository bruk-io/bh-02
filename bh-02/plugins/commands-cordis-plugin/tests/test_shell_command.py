"""`!COMMAND`: the shell-command row's value against a real shell, and the row on a runtime.

The commands run as the person, as they do in bh-02, in a temporary directory of the test's
own; each that leaves a program in the background ends it, or the test does."""

import asyncio
import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from bh_02_keys import COMMANDS, HOST
from commands_cordis_plugin import (
    Ran,
    ShellCommandConfig,
    answer,
    environment,
    registry,
    run_command,
    run_line,
    shell_command,
)
from cordis import Component, Context, Fiber, FiberState, Runtime, component


@dataclass(frozen=True, slots=True)
class _Host:
    """The `host` value, with what the shell-command row reads of it: the variables a key reads."""

    key_envs: Mapping[str, Sequence[str]] = field(default_factory=dict)


def _host(key_envs: Mapping[str, Sequence[str]]) -> Component[None]:
    @component(provide=(HOST,))
    def host(ctx: Context, config: None) -> None:
        ctx.set(HOST, _Host(key_envs))

    return host


def _mounted(rt: Runtime, config: dict[str, Any]) -> Fiber:
    """A shell-command row on `rt`, configured as a layer writes it."""
    row: object = rt.root.use(shell_command, config)
    assert isinstance(row, Fiber)
    return row


_TOLD = "(Before this message the person ran a shell command themselves, in bh-02, not in your REPL:)"
_NEXT = "the model reads this with your next message"


def _alive(pid: int) -> bool:
    """Whether `pid` runs: a zombie nobody reaped yet (a container's init may never) does not."""
    stat = Path(f"/proc/{pid}/stat")
    if Path("/proc/self").exists():  # Linux; darwin has no /proc
        try:
            return stat.read_text().rpartition(")")[2].split()[0] != "Z"
        except FileNotFoundError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _written(path: Path) -> int:
    """The pid a command wrote to `path`, once it has."""
    async with asyncio.timeout(60):
        while not (path.exists() and path.read_text().strip()):
            await asyncio.sleep(0.02)
    return int(path.read_text())


async def _gone(pid: int, within: float = 60.0) -> bool:
    """Whether `pid` stops running within `within` seconds. `run_command` returns when the output
    it read from a program it killed ends, and the kernel closes that program's descriptors while
    it exits, a moment before it is a zombie (measured under load: `R`, then `Z` 0.4 ms later), so
    a program the command has killed can still be running when the command returns."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        await asyncio.sleep(0.01)
    return not _alive(pid)


@contextlib.contextmanager
def _killed(noted: Path) -> Iterator[None]:
    """On the way out, kill the program whose pid a command wrote to `noted`, if it still runs: a
    test that fails leaves no `sleep` behind."""
    try:
        yield
    finally:
        if noted.exists() and (written := noted.read_text().strip()):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(written), signal.SIGKILL)


def _config(tmp_path: Path, timeout: float = 30.0) -> ShellCommandConfig:
    return ShellCommandConfig(cwd=str(tmp_path), timeout=timeout, shell="/bin/sh")


async def test_a_command_runs_in_the_project_and_what_it_printed_is_shown_and_held_for_the_model(
    tmp_path: Path,
) -> None:
    here = tmp_path.resolve()
    said = await run_line("pwd; echo out; echo err >&2; exit 3", config=_config(tmp_path))
    assert isinstance(said, list)
    note, told = said
    assert note == {"type": "note", "text": f"{here}\nout\nerr\nexit status 3; {_NEXT}"}
    assert told == {
        "type": "for_model",
        "text": f"{_TOLD}\n$ pwd; echo out; echo err >&2; exit 3\n{here}\nout\nerr\n"
        "(End of what it printed; exit status 3.)",
    }


async def test_the_command_gets_no_terminal_and_no_input_since_the_app_owns_them(tmp_path: Path) -> None:
    """Its stdin is empty (a `cat` ends at once), its output is captured, and it is in a session
    of its own, so it can't open the terminal to draw over the app."""
    started = time.monotonic()
    ran = await run_command(
        "tty; cat; (echo drawn > /dev/tty) 2>/dev/null || echo no-terminal", _config(tmp_path)
    )
    assert ran == Ran(ran.command, "not a tty\nno-terminal\n", 0)
    assert time.monotonic() - started < 5


async def test_a_command_past_its_timeout_is_stopped_with_what_it_started(tmp_path: Path) -> None:
    started = time.monotonic()
    with _killed(tmp_path / "child"):
        ran = await run_command("sleep 600 & echo $! > child; echo started; wait", _config(tmp_path, 0.5))
        assert time.monotonic() - started < 5
        assert ran.status is None and ran.output == "started\n"
        assert await _gone(int((tmp_path / "child").read_text()))  # the whole process group ended
    note, told = answer(ran, 0.5)
    assert note["text"] == (
        f"started\nstopped at its timeout, 0.5 s (the shell-command row's `timeout` sets it); {_NEXT}"
    )
    assert told["text"].endswith("started\n(End of what it printed; stopped at its timeout, 0.5 s.)")


async def test_a_command_that_closed_its_output_is_still_stopped_at_its_timeout(tmp_path: Path) -> None:
    """Its output ended long before it did: the timeout stops the command itself, not only
    the reading of what it printed."""
    ran = await run_command("echo $$ > shell; exec >/dev/null 2>&1; sleep 30", _config(tmp_path, 0.5))
    assert ran.status is None
    assert not _alive(int((tmp_path / "shell").read_text()))


async def test_a_program_left_holding_the_output_ends_with_the_command_one_that_let_go_does_not(
    tmp_path: Path,
) -> None:
    started = time.monotonic()
    with _killed(tmp_path / "held"):
        ran = await run_command("sleep 600 & echo $! > held; echo done", _config(tmp_path))
        assert ran == Ran(ran.command, "done\n", 0) and time.monotonic() - started < 5
        assert await _gone(int((tmp_path / "held").read_text()))  # nobody would read what it printed
    with _killed(tmp_path / "free"):
        ran = await run_command("sleep 600 > /dev/null 2>&1 & echo $! > free", _config(tmp_path))
        free = int((tmp_path / "free").read_text())
        assert ran.status == 0 and _alive(free)  # its output goes elsewhere: the person's to keep


async def test_a_command_cancelled_while_it_runs_ends_with_its_process_group(tmp_path: Path) -> None:
    """The person leaving bh-02 (the chat row cancels a command once its input closes), or the
    chat row restarting, cancels a command mid-run: nothing is left."""
    running = asyncio.ensure_future(run_command("sleep 600 & echo $! > child; wait", _config(tmp_path)))
    with _killed(tmp_path / "child"):
        child = await _written(tmp_path / "child")
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert await _gone(child)


@pytest.mark.parametrize("cancels", [1, 2])
async def test_a_command_cancelled_before_its_start_returned_ends_with_its_process_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancels: int
) -> None:
    """On a loaded machine the command already runs while bh-02 has yet to hear that it started:
    a cancel then ends the whole group too, not the shell alone, and a second cancel while it
    waits for the start changes nothing."""
    written, real_popen = tmp_path / "child", subprocess.Popen
    running: asyncio.Future[Ran]

    def popen_then_cancel(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        """Start the shell, and cancel the command once it runs, before the start returns."""
        shell = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 60
        while not (written.exists() and written.read_text().strip()) and time.monotonic() < deadline:
            time.sleep(0.01)
        running.cancel()
        if cancels == 2:  # on the next pass of the loop, once the command has taken the first
            asyncio.get_running_loop().call_soon(running.cancel)
        return shell

    monkeypatch.setattr(subprocess, "Popen", popen_then_cancel)
    running = asyncio.ensure_future(run_command("sleep 600 & echo $! > child; wait", _config(tmp_path)))
    with _killed(written):
        with pytest.raises(asyncio.CancelledError):
            await running
        monkeypatch.undo()
        assert await _gone(int(written.read_text()), within=10)


async def test_a_long_output_keeps_its_start_and_its_end(tmp_path: Path) -> None:
    ran = await run_command("head -c 100000 /dev/zero | tr '\\0' x; echo; echo the end", _config(tmp_path))
    assert ran.output.startswith("x" * 6_000 + "\n... [80009 bytes cut here] ...\nxxx")
    assert ran.output.endswith("x\nthe end\n") and len(ran.output) < 20_100


async def test_colour_a_program_writes_anyway_is_taken_out(tmp_path: Path) -> None:
    ran = await run_command(r"printf '\033[31mred\033[0m plain\n'", _config(tmp_path))
    assert ran.output == "red plain\n"


async def test_nothing_a_terminal_acts_on_is_left_in_what_it_printed(tmp_path: Path) -> None:
    """What is shown goes to the person's terminal, so no escape or control character reaches
    it: `tput sgr0`'s `ESC ( B`, line drawing (`ESC ( 0`), `ESC 7`/`ESC 8`, a reset (`ESC c`),
    `ESC # 8`, `ESC =`, a title, a bell, an 8-bit CSI. A line a program wrote over (`\\r`, a
    progress bar) reads as it ended up."""
    printed = (
        r"printf 'AAA\033(0qqq\033(BZZZ\n\0337saved\0338 \033c\033#8\033=keypad\n';"
        r"printf '\033]0;title\007bell\007 \302\23331m\n';"
        r"printf '10%%\r20%%\r30%%\r\ndone\033['"
    )
    ran = await run_command(printed, _config(tmp_path))
    assert ran.output == "AAAqqqZZZ\nsaved keypad\nbell 31m\n30%\ndone"
    tput = await run_command(r"printf 'red'; printf '\033(B\033[m\n'", _config(tmp_path))
    assert tput.output == "red\n"


async def test_a_long_output_is_cut_on_whole_characters(tmp_path: Path) -> None:
    """The start kept ends, and the end kept begins, where a character does: no `é` is split."""
    ran = await run_command(
        "printf '%5999s' '' | tr ' ' a; yes é | head -n 10000 | tr -d '\\n'; printf '!'", _config(tmp_path)
    )
    assert "\ufffd" not in ran.output
    assert ran.output.startswith("a" * 5999 + "\n... [6002 bytes cut here] ...\né")
    assert ran.output.endswith("éé!")


def test_the_host_s_own_variables_stay_out_of_the_command_s_environment() -> None:
    """What the command prints goes to the model, so a Claude credential the person exported, and
    what a launching Claude Code left, are not in its environment; the rest of bh-02's is."""
    given = {
        "PATH": "/bin",
        "HOME": "/home/me",
        "CLAUDE_CODE_OAUTH_TOKEN": "not-a-real-token",
        "CLAUDECODE": "1",
        "ANTHROPIC_BASE_URL": "https://example.invalid",
    }
    assert environment(given) == {"PATH": "/bin", "HOME": "/home/me"}


def test_a_variable_a_models_file_key_reads_stays_out_of_the_command_s_environment() -> None:
    """A key the person declared in the models file is a secret, and what the command prints goes
    to the model: it is withheld, and the rest of the environment is not touched."""
    given = {"PATH": "/bin", "OPENROUTER_API_KEY": "not-a-real-key", "HOME": "/home/me"}
    assert environment(given, {"OPENROUTER_API_KEY"}) == {"PATH": "/bin", "HOME": "/home/me"}
    assert environment(given) == given


async def test_the_command_does_not_see_a_variable_a_key_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BH02_TEST_KEY", "a-secret")
    monkeypatch.setenv("BH02_TEST_MARK", "kept")
    ran = await run_command(
        "echo ${BH02_TEST_KEY:-withheld} ${BH02_TEST_MARK:-gone}", _config(tmp_path), {"BH02_TEST_KEY"}
    )
    assert ran.output == "withheld kept\n"


async def test_the_command_runs_in_bh_02_s_environment_less_the_host_s_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BH02_TEST_MARK", "kept")
    monkeypatch.setenv("CLAUDE_BH02_TEST_MARK", "leaked")
    ran = await run_command("echo $BH02_TEST_MARK ${CLAUDE_BH02_TEST_MARK:-dropped}", _config(tmp_path))
    assert ran.output == "kept dropped\n"


async def test_how_a_command_ended_is_said(tmp_path: Path) -> None:
    ran = await run_command("kill -TERM $$", _config(tmp_path))
    assert ran.status == -signal.SIGTERM
    note, told = answer(ran, 30)
    assert note["text"] == f"(it printed nothing)\nended by SIGTERM; {_NEXT}"
    assert told["text"] == f"{_TOLD}\n$ kill -TERM $$\n(End of what it printed; ended by SIGTERM.)"


async def test_an_empty_command_or_one_that_cannot_start_is_said_and_holds_nothing(tmp_path: Path) -> None:
    said = await run_line("", config=ShellCommandConfig())
    assert said == "type a shell command after !, such as !git status"
    shell = str(tmp_path / "no-such-shell")
    said = await run_line("ls", config=ShellCommandConfig(shell=shell))
    assert isinstance(said, str) and said.startswith("couldn't run 'ls': ")
    assert said.endswith(  # and what to do about it
        f"The shell-command row runs it with its `shell` ({shell}) in its `cwd` (.): give that "
        "row a shell and a directory that exist, in a layer"
    )
    said = await run_line("ls", config=ShellCommandConfig(cwd=str(tmp_path / "gone")))
    assert isinstance(said, str) and said.startswith("couldn't run 'ls': ")
    assert "its `shell` (empty: your $SHELL, else /bin/sh) in its `cwd` (" in said


async def test_the_person_s_own_shell_runs_it_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    ran = await run_command("echo $0", ShellCommandConfig(cwd=str(tmp_path)))
    assert ran.output == "/bin/sh\n"


async def test_the_row_claims_its_prefix_in_the_broker_once_and_takes_it_when_it_leaves(
    tmp_path: Path,
) -> None:
    rt = Runtime()
    rt.root.use(registry)
    rt.root.use(_host({}))
    row = _mounted(rt, {"cwd": str(tmp_path), "shell": "/bin/sh"})
    await rt.settle()
    commands = rt.root.get(COMMANDS)
    assert commands is not None
    assert commands.claims("!echo hi") and not commands.claims("echo hi")
    assert await commands.run("!echo hi") == [{"type": "note", "text": f"hi\nexit status 0; {_NEXT}"}]
    [told] = commands.take_for_model()  # held in the broker for the next message, not answered
    assert told.startswith(_TOLD) and "$ echo hi\nhi\n" in told
    assert "!COMMAND  run COMMAND in your shell, here, as you" in await commands.run("/help")
    second = _mounted(rt, {"shell": "/bin/sh"})
    await rt.settle()
    assert second.outcome is not None  # one prefix, one row
    assert "a prefix named '!' is already registered" in str(second.outcome)
    other = _mounted(rt, {"prefix": "%", "cwd": str(tmp_path)})
    await rt.settle()
    assert other.state is FiberState.ACTIVE and commands.claims("% ls")
    row.retire()
    await row
    await rt.settle()
    assert not commands.claims("!echo hi")  # the row took its prefix with it
    await rt.shutdown()


async def test_the_row_withholds_the_variables_the_host_says_a_key_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BH02_TEST_KEY", "a-secret")
    rt = Runtime()
    rt.root.use(registry)
    rt.root.use(_host({"BH02_TEST_KEY": ("work",)}))
    _mounted(rt, {"cwd": str(tmp_path), "shell": "/bin/sh"})
    await rt.settle()
    commands = rt.root.get(COMMANDS)
    assert commands is not None
    [note] = await commands.run("!echo ${BH02_TEST_KEY:-withheld}")
    assert note["text"].startswith("withheld\n")
    await rt.shutdown()
