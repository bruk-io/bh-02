"""The `bh-02` command with the ui and the model patched to fakes: what it prints, and when."""

import errno
import io
import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner

from bh_02 import main

# A `--model` value from argv bytes that are not UTF-8, as Python hands it over: each byte that
# does not decode becomes a lone surrogate (`os.fsdecode` decodes argv the same way).
_NOT_UTF8 = os.fsdecode(b"claude/\xff")


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    yield tmp_path


def _patch(composition: Callable[..., Path]) -> Path:
    return composition(
        '[[plugin]]\nid = "loop"\nuse = "fragile:echo_model"\n'
        '[[plugin]]\nid = "ui"\nuse = "fragile:one_message_recorded_ui"\n'
    )


def test_trace_goes_to_a_file_because_the_app_owns_the_terminal(
    composition: Callable[..., Path], state: Path
) -> None:
    trace = state / "trace.log"
    result = CliRunner().invoke(
        main, ["--no-jail", "--patch", str(_patch(composition)), "--trace", str(trace)]
    )
    assert result.exit_code == 0, result.output
    lines = trace.read_text().splitlines()
    assert any(line.startswith("active chat#") for line in lines)
    assert any(line.startswith("unbind loop by loop#") for line in lines)  # the unwind is traced too
    assert "active chat#" not in result.output  # nothing of it on the terminal
    assert result.stderr.startswith("session ") and "bh-02 --resume" in result.stderr  # said after the run


def test_a_session_keeps_its_row_reloads_beside_its_transcript_and_trace_hears_the_same_rows(
    composition: Callable[..., Path], state: Path
) -> None:
    """`rows.jsonl` is in the session's directory, for its owner alone; `--trace` is written as before,
    and the rows it traces as reloading are the rows the file keeps."""
    trace = state / "trace.log"
    result = CliRunner().invoke(
        main, ["--no-jail", "--patch", str(_patch(composition)), "--trace", str(trace)]
    )
    assert result.exit_code == 0, result.output
    (session,) = (state / "state" / "bh-02" / "sessions").iterdir()
    log = session / "rows.jsonl"
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    marker, *kept = [json.loads(line) for line in log.read_text().splitlines()]
    assert marker["kind"] == "run"  # the run's start, then its rows
    traced = [
        line.split("#")[0].removeprefix("reload ")
        for line in trace.read_text().splitlines()
        if line.startswith("reload ")
    ]
    assert kept and sorted(record["row"] for record in kept) == sorted(traced)
    assert "chat" in traced and all(record["kind"] == "reload" for record in kept)


def test_a_resumed_sessions_boot_is_one_line_of_its_trajectory_beside_the_first_ones(
    composition: Callable[..., Path], state: Path
) -> None:
    """A session resumed goes on in the same `rows.jsonl`: each run starts its part with a `run` line, so
    the rows the second run comes up with, all seen in the first, are its boot and not a reload each."""
    patch = _patch(composition)
    first = CliRunner().invoke(main, ["--no-jail", "--patch", str(patch)])
    assert first.exit_code == 0, first.output
    resumed = CliRunner().invoke(main, ["--resume", "--patch", str(patch)])
    assert resumed.exit_code == 0, resumed.output
    (session,) = (state / "state" / "bh-02" / "sessions").iterdir()
    kept = [json.loads(line) for line in (session / "rows.jsonl").read_text().splitlines()]
    assert [record["kind"] for record in kept].count("run") == 2
    (session / "transcript.jsonl").touch()  # the fake ui sends no message, and the command wants a transcript
    shown = CliRunner().invoke(main, ["trajectory"])
    assert shown.exit_code == 0, shown.output
    boots = [line for line in shown.output.splitlines() if "row first load" in line]
    assert len(boots) == 2 and " rows in " in boots[0] and " rows in " in boots[1]
    assert "row reload" not in shown.output


def test_a_row_log_that_stops_is_said_once_after_the_app_exits_and_a_healthy_one_is_not(
    composition: Callable[..., Path], state: Path
) -> None:
    """A row log that can't be written ends the log and not the run, and the shell says so once, after
    the app has exited: the file, when the write failed, and the error. Here a link
    stands at the log's name (the appender never follows one), so the first write fails with ELOOP."""
    patch = _patch(composition)
    healthy = CliRunner().invoke(main, ["--no-jail", "--patch", str(patch)])
    assert healthy.exit_code == 0, healthy.output
    assert len(healthy.stderr.splitlines()) == 1  # the farewell, and nothing about the log
    (session,) = (state / "state" / "bh-02" / "sessions").iterdir()
    log = session / "rows.jsonl"
    log.unlink()
    log.symlink_to(state / "elsewhere.jsonl")
    resumed = CliRunner().invoke(main, ["--resume", "--patch", str(patch)])
    assert resumed.exit_code == 0, resumed.output
    *before, farewell = resumed.stderr.splitlines()
    assert farewell.startswith("session ")  # said last, after the line about the log
    (told,) = before
    stamp = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z"
    where, why = re.escape(str(log)), re.escape(os.strerror(errno.ELOOP))
    shown = rf"error: {where} stopped being written \(a write failed at {stamp}\): {why}"
    assert re.fullmatch(rf"{shown}; the row reloads from that write on are not in it", told)
    assert not (state / "elsewhere.jsonl").exists()  # the link was not followed


def test_an_unknown_command_is_refused() -> None:
    result = CliRunner().invoke(main, ["ask", "hi"])
    assert result.exit_code == 2 and "No such command 'ask'" in result.stderr


def _echoing(composition: Callable[..., Path]) -> Path:
    return composition('[[plugin]]\nid = "model"\nuse = "bh_02.testing:echo_model"\n')


def test_run_takes_its_task_from_the_argument_and_reads_nothing_else(
    composition: Callable[..., Path], state: Path
) -> None:
    args = ["--no-jail", "--patch", str(_echoing(composition)), "run", "from the argument"]
    result = CliRunner().invoke(main, args, input="not this")
    assert result.exit_code == 0, result.output
    assert result.stdout == "echo: FROM THE ARGUMENT (message 1)\n"


def test_run_takes_its_task_from_standard_input_without_an_argument(
    composition: Callable[..., Path], state: Path
) -> None:
    args = ["--no-jail", "--patch", str(_echoing(composition)), "run"]
    result = CliRunner().invoke(main, args, input="from standard\ninput\n")
    assert result.exit_code == 0, result.output
    assert result.stdout == "echo: FROM STANDARD INPUT (message 1)\n"


class _Terminal(io.BytesIO):
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("args", "stdin", "said"),
    [
        (["run"], _Terminal(), "no task"),
        (["run", "--allow-all"], _Terminal(), "no task"),
        (["run"], b"", "the task is empty"),
        (["run"], b" \n", "the task is empty"),
        (["run", ""], b"unread", "the task is empty"),
        (["run"], b"caf\xe9", "not valid UTF-8"),
        (["run", _NOT_UTF8], b"", "not valid UTF-8"),
    ],
)
def test_run_without_a_task_it_can_send_is_a_usage_error_and_makes_no_session(
    state: Path, args: list[str], stdin: bytes | io.BytesIO, said: str
) -> None:
    result = CliRunner().invoke(main, ["--no-jail", *args], input=stdin)
    assert result.exit_code == 2, result.output
    assert said in result.stderr
    assert "no sessions" in CliRunner().invoke(main, ["sessions"]).stderr


def test_a_composition_that_cannot_start_is_one_line_and_exit_code_1(
    composition: Callable[..., Path], state: Path
) -> None:
    patch = composition('[[plugin]]\nid = "loop"\ndisabled = true\n[[plugin]]\nid = "ui"\ndisabled = true\n')
    result = CliRunner().invoke(main, ["--no-jail", "--patch", str(patch)])
    assert result.exit_code == 1
    assert "error: could not start" in result.stderr
    assert "bh-02 --resume" not in result.stderr  # nothing to resume: the run never started
    assert "no sessions" in CliRunner().invoke(main, ["sessions"]).stderr  # and none is listed


def test_a_resumed_session_that_cannot_start_is_kept_and_not_offered_a_resume(
    composition: Callable[..., Path], state: Path
) -> None:
    ran = CliRunner().invoke(main, ["--no-jail", "--patch", str(_patch(composition))])
    assert ran.exit_code == 0, ran.output
    patch = composition('[[plugin]]\nid = "loop"\ndisabled = true\n[[plugin]]\nid = "ui"\ndisabled = true\n')
    result = CliRunner().invoke(main, ["--resume", "--patch", str(patch)])
    assert result.exit_code == 1 and "error: could not start" in result.stderr
    assert "bh-02 --resume" not in result.stderr  # it would fail the same way until a layer changes
    assert "did not start and is kept as it was" in result.stderr  # said instead, with what to change
    assert "session.toml" in result.stderr and "--patch file" in result.stderr
    assert CliRunner().invoke(main, ["sessions"]).stdout.count("\n") == 1  # kept


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("[[plugin]\n", "Expected ']]' at the end of an array declaration"),
        ('[[plugin]]\nid = "loop"\nfoo = 1\n', "row 'loop' has unknown fields ['foo']"),
        (
            '[[plugin]]\nuse = "x:y"\n',
            'a [[plugin]] row (use = "x:y") has no \'id\'; add id = "..." naming it',
        ),
        ('[plugin]\nid = "loop"\n', "'plugin' is one table ([plugin], single brackets); write each row as a"),
        ('plugin = ["a"]\n', "'plugin' is an array of values (plugin = [...]); write each row as a"),
        ("plugin = 3\n", "'plugin' is a number (3); write each row as a [[plugin]] table"),
        ('[[plugin]]\nid = "loop"\nuse = 3\n', "row 'loop': 'use' is a number (3); it must be a string"),
        (
            '[[plugin]]\nid = "loop"\nconfig = "x"\n',
            "row 'loop': 'config' is a string (\"x\"); it must be a table",
        ),
    ],
)
def test_a_patch_that_cannot_be_read_is_one_line_exit_code_1_and_no_session(
    state: Path, text: str, why: str
) -> None:
    patch = state / "mine.toml"
    patch.write_text(text)
    result = CliRunner().invoke(main, ["--patch", str(patch)])
    assert result.exit_code == 1
    assert result.stderr.startswith(f"error: {patch}: {why}")  # the path once, then cordis's reason
    assert result.stderr.endswith("; fix the file or drop it\n") and result.stderr.count("\n") == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "no sessions" in CliRunner().invoke(main, ["sessions"]).stderr  # none left behind


def test_a_resumed_session_whose_layer_is_broken_says_which_file(
    composition: Callable[..., Path], state: Path
) -> None:
    runner = CliRunner()
    assert runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))]).exit_code == 0
    (layer,) = (state / "state").glob("bh-02/sessions/*/session.toml")
    layer.write_text("not toml at all\n")
    result = runner.invoke(main, ["--resume"])
    assert result.exit_code == 1 and "Traceback" not in result.output
    assert f"error: {layer}: " in result.stderr and "; fix the file or drop it" in result.stderr


def test_resuming_with_a_model_when_the_session_s_layer_is_broken_says_which_file(
    composition: Callable[..., Path], state: Path
) -> None:
    runner = CliRunner()
    assert runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))]).exit_code == 0
    (layer,) = (state / "state").glob("bh-02/sessions/*/session.toml")
    layer.write_text("[[plugin]\n")
    result = runner.invoke(main, ["--resume", "--model", "claude/haiku"])
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert result.stderr.startswith(f"error: {layer}: ") and "; fix the file or drop it" in result.stderr
    assert layer.read_text() == "[[plugin]\n"  # left for the person to fix, not rewritten


def test_a_bare_resume_with_no_sessions_says_there_are_none_yet(state: Path) -> None:
    result = CliRunner().invoke(main, ["--resume"])
    assert result.exit_code == 2
    assert "no sessions in this directory yet; run bh-02 to start one" in result.stderr
    assert "''" not in result.stderr
    named = CliRunner().invoke(main, ["--resume", "nope"])
    assert "no session 'nope' in this directory" in named.stderr


def test_the_exit_line_names_the_session_unless_a_bare_resume_would_find_it(
    composition: Callable[..., Path], state: Path
) -> None:
    runner = CliRunner()
    first = runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))])
    assert first.exit_code == 0 and first.stderr.rstrip().endswith("(uv run bh-02 --resume to continue it)")
    older = first.stderr.split()[1]
    assert runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))]).exit_code == 0
    again = runner.invoke(main, ["--resume", older, "--patch", str(_patch(composition))])
    assert again.exit_code == 0, again.output
    assert again.stderr.rstrip().endswith(f"(uv run bh-02 --resume {older} to continue it)")  # not the newest


def _broken_record(state: Path, name: str = "20260101-000000-dead") -> Path:
    """A session directory whose meta.json is not JSON (a crash mid-write, a bad hand edit)."""
    record = state / "state" / "bh-02" / "sessions" / name
    record.mkdir(parents=True)
    (record / "meta.json").write_text('{"id": "20260101-000000-dead", "cwd": ')
    return record


def test_sessions_skips_a_broken_record_and_names_it_on_stderr(
    composition: Callable[..., Path], state: Path
) -> None:
    record = _broken_record(state)
    runner = CliRunner()
    alone = runner.invoke(main, ["sessions"])
    assert alone.exit_code == 0 and alone.stdout == "" and "no sessions" not in alone.stderr
    assert alone.stderr.startswith(f"warning: skipped session record {record / 'meta.json'} can't be read")
    assert "(not JSON: Expecting value" in alone.stderr
    assert alone.stderr.endswith(f"); fix it or remove {record}\n") and alone.stderr.count("\n") == 1
    ran = runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))])
    assert ran.exit_code == 0, ran.output  # a run's exit line lists the sessions too
    listing = runner.invoke(main, ["sessions"])
    assert listing.exit_code == 0 and len(listing.stdout.splitlines()) == 1
    assert listing.stderr.count("warning: skipped") == 1


def test_resume_skips_a_broken_record_and_says_why_when_it_is_named(
    composition: Callable[..., Path], state: Path
) -> None:
    record = _broken_record(state)
    runner = CliRunner()
    bare = runner.invoke(main, ["--resume"])
    assert bare.exit_code == 2 and "no sessions in this directory yet" in bare.stderr
    named = runner.invoke(main, ["--resume", "dead"])
    assert named.exit_code == 2 and "Traceback" not in named.output
    assert f"can't resume {record.name}: session record {record / 'meta.json'}" in named.stderr
    assert f"fix it or remove {record}" in named.stderr
    assert runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))]).exit_code == 0
    resumed = runner.invoke(main, ["--resume", "--patch", str(_patch(composition))])
    assert resumed.exit_code == 0, resumed.output  # the newest readable one


def test_a_model_name_that_is_not_utf8_is_a_usage_error_and_makes_no_session(state: Path) -> None:
    """Bytes of argv that are not UTF-8 reach the program as a lone surrogate, which no layer can
    hold: refused as a one-line usage error before a session directory is made, not a traceback
    after one."""
    result = CliRunner().invoke(main, ["--no-jail", "--model", _NOT_UTF8])
    assert result.exit_code == 2 and isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert result.stderr.splitlines()[-1] == (
        "Error: Invalid value for '--model': 'claude/\\udcff' is not valid UTF-8; "
        "write the model's name in UTF-8"
    )
    assert not (state / "state" / "bh-02" / "sessions").exists()  # no directory, no meta.json


def test_a_resume_with_a_model_name_that_is_not_utf8_changes_nothing(
    composition: Callable[..., Path], state: Path
) -> None:
    runner = CliRunner()
    assert runner.invoke(main, ["--no-jail", "--patch", str(_patch(composition))]).exit_code == 0
    before = {path: path.read_bytes() for path in (state / "state").rglob("*") if path.is_file()}
    result = runner.invoke(main, ["--resume", "--model", _NOT_UTF8])
    assert result.exit_code == 2 and "Traceback" not in result.output
    assert result.stderr.splitlines()[-1] == (
        "Error: Invalid value for '--model': 'claude/\\udcff' is not valid UTF-8; "
        "write the model's name in UTF-8"
    )
    after = {path: path.read_bytes() for path in (state / "state").rglob("*") if path.is_file()}
    assert after == before  # the session's layer and record are as they were, and no other file
