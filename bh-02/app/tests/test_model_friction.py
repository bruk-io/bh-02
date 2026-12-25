"""`scripts/model-friction` over transcripts on disk: its startup-file signal counts a model that
wrote the project's startup file (`.bh-02/startup.py`), and its reuse signal counts work done again
that a variable already held."""

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "model-friction"


def _startup_findings(sessions: Path, codes: Sequence[str]) -> list[str]:
    """Run the script over one session whose model made a `python` call with each of `codes`,
    and return the codes it counted as writing a startup file."""
    session = sessions / "session-1"
    session.mkdir(parents=True)
    calls = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": f"c{n}", "name": "python", "input": {"code": code}}],
        }
        for n, code in enumerate(codes)
    ]
    (session / "transcript.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
    ran = subprocess.run(
        [sys.executable, str(_SCRIPT), "--sessions", str(sessions), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    found = [json.loads(line) for line in ran.stdout.splitlines()]
    return [f["detail"] for f in found if f["signal"] == "startup_file"]


def test_a_session_whose_model_wrote_its_startup_file_is_counted(tmp_path: Path) -> None:
    """A model that writes `.bh-02/startup.py` is keeping functions for later sessions."""
    code = "from pathlib import Path\nPath('.bh-02/startup.py').write_text('def sh(): pass')"
    assert _startup_findings(tmp_path, [code]) == [" ".join(code.split())]


def test_reading_a_startup_file_or_writing_another_is_not_counted(tmp_path: Path) -> None:
    codes = [
        "print(open('.bh-02/startup.py').read())",
        "from pathlib import Path\nPath('.bh-02/notes.py').write_text('x')",
    ]
    assert _startup_findings(tmp_path, codes) == []


def _reuse_findings(sessions: Path, inputs: Sequence[tuple[str, str]], runs: Sequence[str] = ()) -> list[str]:
    """Run the script over one session whose model ran each of `inputs` (code, result) as a python
    call, a minute apart from 10:00, with a run of bh-02 starting at each of `runs`; return the
    details of its reuse misses."""
    session = sessions / "session-1"
    session.mkdir(parents=True)
    lines = []
    for n, (code, result) in enumerate(inputs):
        call = {"id": f"c{n}", "name": "python", "input": {"code": code}}
        lines.append({"role": "assistant", "content": "", "tool_calls": [call]})
        at = f"2026-10-29T10:{n:02}:00.000Z"
        lines.append(
            {"role": "tool", "content": result, "call_id": f"c{n}", "asides": [], "call": {"at": at}}
        )
    (session / "transcript.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    starts = ["2026-10-29T09:59:00.000Z", *runs]
    (session / "rows.jsonl").write_text(
        "".join(json.dumps({"at": at, "kind": "run"}) + "\n" for at in starts)
    )
    ran = subprocess.run(
        [sys.executable, str(_SCRIPT), "--sessions", str(sessions), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    found = [json.loads(line) for line in ran.stdout.splitlines()]
    return [f["detail"] for f in found if f["signal"] == "reuse_miss"]


def test_an_input_a_run_with_nobody_to_ask_refused_is_counted_as_declined(tmp_path: Path) -> None:
    session = tmp_path / "session-1"
    session.mkdir(parents=True)
    refusals = [
        "denied: the person said no to this call, so it did not run",
        "denied: this run has nobody to ask and did not allow this call, so it did not run",
    ]
    lines = []
    for n, result in enumerate(refusals):
        call = {"id": f"c{n}", "name": "python", "input": {"code": f"x = {n}"}}
        lines.append({"role": "assistant", "content": "", "tool_calls": [call]})
        lines.append({"role": "tool", "content": result, "call_id": f"c{n}", "asides": []})
    (session / "transcript.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    ran = subprocess.run(
        [sys.executable, str(_SCRIPT), "--sessions", str(tmp_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    found = [json.loads(line) for line in ran.stdout.splitlines()]
    assert [f["detail"] for f in found if f["signal"] == "declined"] == ["x = 0", "x = 1"]


_SEARCH = "hits = [p for p in Path('.').rglob('*.py') if 'retries' in p.read_text()]"
_PROGRAM = "files = subprocess.run(['git', 'ls-files'], capture_output=True, text=True).stdout"
_READ = "text = Path('a.py').read_text()"


def test_a_search_kept_and_run_again_is_a_reuse_miss(tmp_path: Path) -> None:
    """The same work, kept in the same name again, is a miss that says so."""
    found = _reuse_findings(tmp_path, [(_SEARCH, "3"), ("print(len(hits))", "3"), (_SEARCH, "")])
    assert len(found) == 1 and found[0].startswith("input 3, kept again in `hits`")


def test_a_program_kept_and_run_again_under_another_name_is_a_reuse_miss(tmp_path: Path) -> None:
    again = "listed = subprocess.run(['git', 'ls-files'], capture_output=True, text=True).stdout"
    found = _reuse_findings(tmp_path, [(_PROGRAM, ""), (again, "")])
    assert len(found) == 1 and "held by `files`, kept again as `listed`" in found[0]


def test_a_file_read_again_unchanged_is_a_reuse_miss(tmp_path: Path) -> None:
    found = _reuse_findings(tmp_path, [(_READ, ""), ("print(Path('a.py').read_text().count('x'))", "2")])
    assert len(found) == 1 and "held by `text`, computed again" in found[0]


def test_work_done_again_in_a_new_repl_is_not_a_reuse_miss(tmp_path: Path) -> None:
    """After the REPL was started again, or bh-02 was resumed, the variable is gone: doing the work
    again is right."""
    restarted = "(the REPL was started again; what earlier inputs defined is gone)\n"
    assert _reuse_findings(tmp_path / "restart", [(_SEARCH, ""), (_SEARCH, restarted)]) == []
    resumed = ["2026-10-29T10:00:30.000Z"]
    assert _reuse_findings(tmp_path / "resume", [(_SEARCH, ""), (_SEARCH, "")], resumed) == []


def test_a_result_carrying_the_namespace_line_is_read_as_before(tmp_path: Path) -> None:
    """The line `(namespace: + hits (list, 3 items))` comes after the restart aside and before the
    output: a new REPL is still seen, and a miss is still counted when the line is there."""
    restarted = (
        "(the REPL was started again; what earlier inputs defined is gone. the earlier REPL's names "
        "are gone: hits)\n(namespace: + hits (list, 3 items))\n3"
    )
    assert _reuse_findings(tmp_path / "restart", [(_SEARCH, ""), (_SEARCH, restarted)]) == []
    line = "(namespace: + hits (list, 3 items))\n3"
    found = _reuse_findings(tmp_path / "miss", [(_SEARCH, line), ("print(len(hits))", "3"), (_SEARCH, line)])
    assert len(found) == 1 and found[0].startswith("input 3, kept again in `hits`")


def test_work_done_again_after_something_could_change_it_is_not_a_reuse_miss(tmp_path: Path) -> None:
    """A file written, a program that may change files, a name the work reads bound again, the
    variable bound to something else: each makes the work worth doing again."""
    between = [
        "Path('a.py').write_text('x = 1')",
        "subprocess.run(['git', 'checkout', 'main'], capture_output=True)",
        "text = ''",
    ]
    for n, middle in enumerate(between):
        assert _reuse_findings(tmp_path / str(n), [(_READ, ""), (middle, ""), (_READ, "")]) == [], middle
    read = "name = 'a.py'\ntext = Path(name).read_text()"
    assert _reuse_findings(tmp_path / "rebound", [(read, ""), (read, "")]) == []


def test_work_not_kept_or_kept_by_an_input_that_failed_is_not_a_reuse_miss(tmp_path: Path) -> None:
    """Only what a variable holds can be reused: printed work, or work in an input that raised, was
    never kept."""
    shown = "print(Path('a.py').read_text())"
    assert _reuse_findings(tmp_path / "shown", [(shown, ""), (shown, "")]) == []
    failed = "Traceback (most recent call last):\n  ...\nKeyError: 'x'"
    assert _reuse_findings(tmp_path / "failed", [(_READ + "\nd['x']", failed), (_READ, "")]) == []


def test_a_read_only_program_between_does_not_hide_a_reuse_miss(tmp_path: Path) -> None:
    status = "print(subprocess.run(['git', 'status'], capture_output=True, text=True).stdout)"
    assert len(_reuse_findings(tmp_path, [(_READ, ""), (status, ""), (_READ, "")])) == 1


def test_a_file_read_again_after_any_kind_of_change_is_not_a_reuse_miss(tmp_path: Path) -> None:
    """A file changes by more than `write_text`, and by code the input doesn't show: a function
    defined earlier, a runner imported earlier. Whatever is not known only to read forgets."""
    between = [
        "Path('a.py').write_bytes(b'x = 1')",
        "Path('a.py').unlink()",
        "Path('b.py').rename('a.py')",
        "Path('b.py').replace('a.py')",
        "shutil.copy('b.py', 'a.py')",
        "os.replace('b.py', 'a.py')",
        "fix()",
        "search()",
        "run(['sed', '-i', '', 's/x/y/', 'a.py'])",
        "subprocess.run(command, capture_output=True)",
        "subprocess.run(f'cat {names}', shell=True, capture_output=True)",
        "subprocess.run(['find', '.', '-name', 'a.py', '-delete'], capture_output=True)",
        "list(map(os.unlink, ['a.py']))",
        "out.write('x')",
        "tools.search(pattern='x')",
        "Path('a.py').open('r+')",
    ]
    for n, middle in enumerate(between):
        assert _reuse_findings(tmp_path / str(n), [(_READ, ""), (middle, ""), (_READ, "")]) == [], middle


def test_work_that_only_reads_between_does_not_hide_a_reuse_miss(tmp_path: Path) -> None:
    between = [
        "print(len(text.splitlines()), sorted(set(text.split()))[:5])",
        "print(text.replace('x', 'y').count('y'))",
        "lines = [l.strip() for l in text.splitlines() if l.startswith('def ')]\nlines.sort()",
        "with open('b.py') as f:\n    other = f.read()",
        "print(Path('b.py').open(encoding='utf-8').read())",
        "found = re.findall(r'x', text)\ncopied = found.copy()",
    ]
    for n, middle in enumerate(between):
        assert len(_reuse_findings(tmp_path / str(n), [(_READ, ""), (middle, ""), (_READ, "")])) == 1, middle


def _counted_across(sessions: Path, between: Sequence[str]) -> list[str]:
    """Those of `between` that, run between two reads of a file, leave the second counted as a miss."""
    return [
        middle
        for n, middle in enumerate(between)
        if _reuse_findings(sessions / str(n), [(_READ, ""), (middle, ""), (_READ, "")])
    ]


def test_a_module_level_open_that_writes_is_not_read_as_a_path_opened_to_read(tmp_path: Path) -> None:
    """`io.open(path, mode)` takes the path first, a path's own `open` the mode: a receiver the
    script cannot tell apart is read only when no argument could be a writing mode."""
    between = [
        "io.open('b.py', 'w')",
        "codecs.open('b.py', 'w')",
        "gzip.open('b.gz', mode='wb')",
        "print('x', file=io.open('b.py', 'w'))",
        "with io.open('b.py', 'w') as g:\n    print(1, file=g)",
        "p.open(mode)",
        "p.open(*args)",
        "open('b.py', **options)",
        "open('b.py', opener=fix)",
    ]
    assert _counted_across(tmp_path, between) == []


def test_a_program_that_is_not_spelled_out_or_may_write_forgets(tmp_path: Path) -> None:
    """A word held in a variable may be a writing flag or an output file, and some programs write
    with no redirect: none of these is known only to read."""
    lists = [
        "['find', root, '-name', 'a.py', '-delete']",
        "['sort', src, '-o', 'a.py']",
        "['cat', *names]",
        "['git', 'diff', ref]",
        "['sort', '--output=a.py', 'b']",
        "['sort', '-oa.py', 'b']",
        "['sort', '-uo', 'a.py', 'b']",
        "['tree', '-oa.py']",
        "['uniq', 'b', 'a.py']",
        "['git', 'diff', '--output=a.py']",
        "['find', '.', '-fprintf', 'a.py', 'x']",
        "['find', '.', '-fls', 'a.py']",
        "['find', '.', '-okdir', 'rm', '{}', ';']",
    ]
    shell = [
        "git checkout . && git status",
        "git status; git stash",
        "echo `rm a.py`",
        'echo "$(rm a.py)"',
        "cat b.py &> a.py",
        "cat b.py >& a.py",
        "cat b.py >| a.py",
        "cat b.py |& tee a.py",
    ]
    between = [f"subprocess.run({words}, capture_output=True)" for words in lists]
    between += [f"subprocess.run({line!r}, shell=True, capture_output=True)" for line in shell]
    assert _counted_across(tmp_path, between) == []


def test_reading_opens_and_programs_between_do_not_hide_a_reuse_miss(tmp_path: Path) -> None:
    lines = [
        "git -C sub log --oneline | sort -r | uniq -c",
        "find . -name '*.py' 2>/dev/null | wc -l",
        "grep -o x b.py > /dev/null 2>&1",
        "git status && git diff",
    ]
    between = [f"subprocess.run({line!r}, shell=True, capture_output=True)" for line in lines]
    between += ["p.open().read()", "p.open('rb').read()", "open('b.py', 'r').read()"]
    assert _counted_across(tmp_path, between) == between


def test_a_write_behind_joined_punctuation_or_a_quiet_argument_forgets(tmp_path: Path) -> None:
    """A parenthesis written against another operator is one word to the splitter, hiding the next
    command or the redirect; `rg --pre` runs a program; `uniq -` writes its second operand."""
    shell = [
        "(cat b);rm a.py",
        "cat b;(rm a.py)",
        "cat b &&(rm a.py)",
        "(cat b)>a.py",
        "cat <(rm a.py)",
        "cat b >(tee a.py)",
        "rg --pre ./fix x",
        "cat b | uniq - a.py",
    ]
    between = [f"subprocess.run({line!r}, shell=True, capture_output=True)" for line in shell]
    assert _counted_across(tmp_path, between) == []


def test_loading_and_asking_about_paths_between_do_not_hide_a_reuse_miss(tmp_path: Path) -> None:
    between = [
        "data = json.load(open('b.json'))",
        "found = os.path.isfile('b'), os.path.isdir('b'), os.path.getsize('b'), Path('b').is_symlink()",
        "parts = os.path.basename('b/c'), os.path.dirname('b/c'), os.path.splitext('b.py')",
        "low = text.casefold()",
        "subprocess.run('(cat b) | wc -l', shell=True, capture_output=True)",
        "subprocess.run(['rg', '--pretty', 'x'], capture_output=True)",
    ]
    assert _counted_across(tmp_path, between) == between
