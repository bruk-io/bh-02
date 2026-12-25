"""`scripts/output-cost` over hand-written session directories: the size distribution per python
input, the largest tenth's share, the cut inputs, what cleaning would remove (ANSI codes,
carriage-return redraws, runs of identical lines) with examples, and nothing written."""

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "output-cost"
_CHANGED = "(bh-02: your instructions have changed since this conversation began."

type Entry = dict[str, Any]


def ran(number: int, result: str, *, tool: str = "python", asides: Sequence[str] = ()) -> list[Entry]:
    """A call of `tool` and the `tool` entry answering it, its asides after the result."""
    call = {"id": f"c{number}", "name": tool, "input": {"code": f"print({number})"}}
    content = result + "".join(f"\n\n{aside}" for aside in asides)
    return [
        {"role": "assistant", "content": "", "tool_calls": [call]},
        {"role": "tool", "call_id": call["id"], "content": content, "asides": list(asides)},
    ]


def _write(path: Path, entries: Sequence[Entry]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


def _results(sessions: Path, *results: str) -> None:
    """One session whose python inputs gave `results`, in order."""
    _write(sessions / "s1" / "transcript.jsonl", [e for n, r in enumerate(results) for e in ran(n, r)])


def _script(sessions: Path, *args: str) -> str:
    done = subprocess.run(
        [sys.executable, str(_SCRIPT), "--sessions", str(sessions), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def _figures(sessions: Path, *args: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(_script(sessions, "--json", *args))
    return found


def test_the_size_distribution_is_by_nearest_rank(tmp_path: Path) -> None:
    _results(tmp_path, *("x" * n for n in range(200, 0, -1)))
    found = _figures(tmp_path)
    assert found["inputs"] == 200
    assert found["size"] == {"median": 100, "p90": 180, "p99": 198, "largest": 200}


def test_no_input_has_no_distribution(tmp_path: Path) -> None:
    _write(tmp_path / "s1" / "transcript.jsonl", [{"role": "user", "content": "hi"}])
    found = _figures(tmp_path)
    assert found["inputs"] == 0
    assert found["size"] == {"median": None, "p90": None, "p99": None, "largest": None}
    assert found["top_tenth"]["share_of_tool_results"] is None
    assert found["cleanable"]["total"]["share"] is None


def test_the_largest_tenths_share_is_of_every_tools_result(tmp_path: Path) -> None:
    entries = [e for n in range(10) for e in ran(n, "x" * 10)]
    entries += ran(10, "y" * 910)
    entries += ran(11, "z" * 90, tool="agent")
    _write(tmp_path / "s1" / "transcript.jsonl", entries)
    found = _figures(tmp_path)
    assert found["inputs"] == 11
    assert found["python_characters"] == 1010
    assert found["tool_result_characters"] == 1100
    # a tenth of 11 inputs, rounded up, is 2: the 910 and one 10
    assert found["top_tenth"] == {"inputs": 2, "characters": 920, "share_of_tool_results": 920 / 1100}


def test_an_inputs_size_leaves_out_what_the_loop_told_with_it(tmp_path: Path) -> None:
    entries = ran(1, "abc", asides=["(a rule for this file)"])
    entries += ran(2, f"de\n\n{_CHANGED} A branch.)")
    _write(tmp_path / "s1" / "transcript.jsonl", entries)
    found = _figures(tmp_path)
    assert found["python_characters"] == 5


def test_a_call_that_never_ran_is_not_an_input(tmp_path: Path) -> None:
    _results(
        tmp_path,
        "denied: the person said no to this call, so it did not run",
        "not run: the person stopped the reply before this call started, so none of it ran",
        "interrupted: the person stopped this call before it finished; it may have partly run",
        "error: python needs `code`",
        "error: the REPL could not be started again (the jail is broken), so this input did not run; "
        "the next input tries again",
        "error: what a program printed",
    )
    found = _figures(tmp_path)
    assert found["inputs"] == 1
    assert found["not_run"] == 5


def test_cut_inputs_are_counted_by_the_workers_marker(tmp_path: Path) -> None:
    saved = "a\n... [500 characters cut here; all of it is in /tmp/bh-02-inputs-x/input-1.txt] ...\nb"
    unsaved = "a\n... [30 characters cut here] ...\nb"
    source = 'return f"{head}\\n... [{cut} characters cut here{where}] ...\\n{tail}"'
    _results(tmp_path, saved, unsaved + "\n" + unsaved, source, "short")
    found = _figures(tmp_path)
    assert found["cut"] == {"inputs": 2, "characters": 560}


def test_ansi_codes_are_measured(tmp_path: Path) -> None:
    coloured = "\x1b[1;31mFAIL\x1b[0m \x1b]0;title\x07ok"
    _results(tmp_path, coloured, "plain")
    found = _figures(tmp_path)
    removed = len(coloured) - len("FAIL ok")
    total = len(coloured) + len("plain")
    assert found["cleanable"]["ansi"] == {"characters": removed, "inputs": 1, "share": removed / total}
    assert found["cleanable"]["redraws"]["characters"] == 0
    assert found["cleanable"]["repeats"]["characters"] == 0


def test_a_carriage_return_redraw_keeps_the_last_state_and_crlf_is_no_redraw(tmp_path: Path) -> None:
    bar = "10%\r50%\r100%"
    _results(tmp_path, bar + "\ndone", "one\r\ntwo\r\n.")
    found = _figures(tmp_path)
    assert found["cleanable"]["redraws"]["characters"] == len("10%\r50%\r")
    assert found["cleanable"]["redraws"]["inputs"] == 1


def test_a_run_of_identical_lines_counts_every_line_past_the_first(tmp_path: Path) -> None:
    _results(tmp_path, "warn\nwarn\nwarn\nother\nwarn")
    found = _figures(tmp_path)
    assert found["cleanable"]["repeats"]["characters"] == 2 * len("warn\n")


def test_each_cleaning_counts_only_what_the_ones_before_it_left(tmp_path: Path) -> None:
    # coloured redraws that read alike once cleaned: the codes, then the redraws, then the repeat
    line = "1%\r\x1b[32mdone\x1b[0m"
    _results(tmp_path, f"{line}\n{line}")
    found = _figures(tmp_path)["cleanable"]
    assert found["ansi"]["characters"] == 2 * len("\x1b[32m\x1b[0m")
    assert found["redraws"]["characters"] == 2 * len("1%\r")
    assert found["repeats"]["characters"] == len("done\n")
    total = found["ansi"]["characters"] + found["redraws"]["characters"] + found["repeats"]["characters"]
    assert found["total"] == {"characters": total, "inputs": 1, "share": total / (2 * len(line) + 1)}


def test_the_examples_are_the_inputs_with_the_most_of_each(tmp_path: Path) -> None:
    _results(
        tmp_path,
        "\x1b[0mlittle",
        "\x1b[0m\x1b[0m\x1b[0mmuch",
        "a\rb",
        "same\nsame\nsame",
    )
    examples = _figures(tmp_path, "--examples", "1")["examples"]
    assert [e["removed"] for e in examples["ansi"]] == [12]
    assert "\\x1b[0m" in examples["ansi"][0]["excerpt"]
    assert "\\r" in examples["redraws"][0]["excerpt"]
    assert examples["repeats"][0]["excerpt"] == "3 x 'same'"
    (largest,) = examples["largest"]
    assert largest["session"] == "s1"
    assert largest["characters"] == len("\x1b[0m\x1b[0m\x1b[0mmuch")
    assert largest["code"] == "print(1)"


def test_backups_and_sub_agents_are_read(tmp_path: Path) -> None:
    _write(tmp_path / "s1" / "transcript.jsonl", ran(1, "a"))
    _write(tmp_path / "s1" / "transcript.jsonl.bak", ran(1, "bb"))
    _write(tmp_path / "s1" / "transcript.jsonl.bak.2", ran(1, "ccc"))
    _write(tmp_path / "s1" / "agents" / "scout" / "transcript.jsonl", ran(1, "dddd"))
    _write(tmp_path / "s1" / "transcript.jsonl.torn", ran(1, "eeeee"))
    found = _figures(tmp_path)
    assert found["sessions"] == 1
    assert found["inputs"] == 4
    assert found["python_characters"] == 10
    assert found["examples"]["largest"][0]["agent"] == "scout"


def test_model_keeps_only_the_sessions_that_started_on_it(tmp_path: Path) -> None:
    for session, model, result in (("s1", "e/a", "a"), ("s2", "e/b", "bb")):
        _write(tmp_path / session / "transcript.jsonl", ran(1, result))
        (tmp_path / session / "meta.json").write_text(json.dumps({"stack": model}))
    found = _figures(tmp_path, "--model", "e/b")
    assert (found["sessions"], found["python_characters"]) == (1, 2)


def test_the_text_report_has_every_figure(tmp_path: Path) -> None:
    _results(tmp_path, "\x1b[0mx\ny\ny")
    said = _script(tmp_path)
    for part in ("median", "99th", "largest tenth", "cut", "ANSI", "redraws", "identical lines"):
        assert part in said


def test_no_sessions_directory_says_where_to_look(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, str(_SCRIPT), "--sessions", str(tmp_path / "none")],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert "--sessions" in done.stderr


def _listing(root: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(root)): (p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(root.rglob("*"))
    }


def test_the_script_writes_nothing_into_a_session(tmp_path: Path) -> None:
    session = tmp_path / "s1"
    _write(session / "transcript.jsonl", ran(1, "a\na"))
    _write(session / "transcript.jsonl.bak", ran(1, "b"))
    _write(session / "agents" / "a" / "transcript.jsonl", ran(1, "c"))
    for path in [*session.rglob("*")]:
        os.utime(path, (1_000_000, 1_000_000))
    before = _listing(tmp_path)
    _script(tmp_path)
    _script(tmp_path, "--json")
    assert _listing(tmp_path) == before
