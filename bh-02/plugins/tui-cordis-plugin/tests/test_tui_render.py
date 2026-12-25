"""What events, lifecycle changes and a jail's grades say: text, or Content styled in theme tokens."""

from textual.content import Content

from tui_cordis_plugin import frame, render


def _styles(content: Content) -> dict[str, str]:
    """Each styled run of text in `content`, and its style."""
    return {content.plain[span.start : span.end]: str(span.style) for span in content.spans}


def test_an_input_is_its_name_over_its_code_highlighted_and_other_calls_one_line() -> None:
    call = {"name": "python", "input": {"code": "x = 1\nprint(x)"}}
    assert render.tool_call_head(call) == "python"
    clip = render.tool_call_code(call)
    assert clip is not None and clip.hidden == 0
    code = render.clip_head(clip)
    assert code.plain == "x = 1\nprint(x)"
    assert _styles(code).get("print", "").startswith("$")  # highlighted, in the theme's tokens
    invented = {"name": "read_file", "input": {"path": "a.txt"}}  # a call a model made up
    assert render.tool_call_head(invented) == "read_file(path='a.txt')"
    assert render.tool_call_code(invented) is None


def test_long_code_is_cut_and_says_how_much() -> None:
    clip = render.tool_call_code({"name": "python", "input": {"code": "\n".join(map(str, range(45)))}})
    assert clip is not None and clip.hidden == 5
    assert render.clip_head(clip).plain.splitlines()[-1] == "39"
    assert render.clip_rest(clip).plain == "40\n41\n42\n43\n44"
    assert render.clip_label(clip, opened=False) == "▶ 5 more lines"
    assert render.clip_label(clip, opened=True) == "▼ 5 more lines"


def test_a_long_result_is_cut_to_a_glance_and_its_rest_is_what_opening_it_adds() -> None:
    clip = render.tool_result_body({"content": "\n".join(str(n) for n in range(20))})
    assert clip.hidden == 8
    assert render.clip_head(clip).plain.splitlines() == [*map(str, range(12))]
    assert render.clip_rest(clip).plain.splitlines() == [*map(str, range(12, 20))]
    assert render.clip_label(clip, opened=False) == "▶ 8 more lines"
    only = render.tool_result_body({"content": "\n".join(str(n) for n in range(13))})
    assert render.clip_label(only, opened=False) == "▶ 1 more line"  # not "1 more lines"
    empty = render.tool_result_body({"content": ""})
    assert render.clip_head(empty).plain == "(no output)" and empty.hidden == 0


def test_a_result_that_fits_is_not_cut() -> None:
    """Twelve lines of a result and forty of code or a diff are whole; one more is cut."""
    assert render.tool_result_body({"content": "\n".join(map(str, range(12)))}).hidden == 0
    assert render.tool_result_body({"content": "\n".join(map(str, range(13)))}).hidden == 1
    code = {"name": "python", "input": {"code": "\n".join(map(str, range(40)))}}
    clip = render.tool_call_code(code)
    assert clip is not None and clip.hidden == 0
    diff = "@@ -1 +1 @@\n" + "\n".join(f"+{n}" for n in range(39))
    assert render.tool_result_body({"content": diff}).hidden == 0
    assert render.tool_result_body({"content": diff + "\n+x"}).hidden == 1


def test_the_rest_of_a_diff_is_coloured_as_the_first_lines_are() -> None:
    diff = "@@ -1,50 +1,50 @@\n" + "\n".join(f"{'-' if n % 2 else '+'}line {n}" for n in range(60))
    clip = render.tool_result_body({"content": diff})
    assert clip.hidden == 61 - 40
    head, rest = render.clip_head(clip), render.clip_rest(clip)
    assert head.plain.splitlines()[0] == "@@ -1,50 +1,50 @@" and rest.plain.splitlines()[0] == "-line 39"
    assert _styles(rest)["-line 39"] == "$text-error" and _styles(rest)["+line 40"] == "$text-success"


def test_the_rest_of_code_is_highlighted_from_its_first_line_not_from_the_cut() -> None:
    """A string that began above the cut goes on being one below it: the rest is cut from the
    whole highlighted, not highlighted by itself."""
    lines = ["x = 1"] * 38 + ['s = """a docstring', "print(1)  # still in the string", '"""', "print(2)"]
    clip = render.tool_call_code({"name": "python", "input": {"code": "\n".join(lines)}})
    assert clip is not None and clip.hidden == 2 and clip.shown == 40
    rest = render.clip_rest(clip)
    assert rest.plain.splitlines() == ['"""', "print(2)"]
    inside = render.clip_rest(render.Clip("code", tuple(lines), 39))  # cut inside the string
    assert inside.plain.splitlines()[0] == "print(1)  # still in the string"
    line = "print(1)  # still in the string"
    assert _styles(inside)[line] == "$text-success 90%"  # a string, as in the whole
    first = {str(span.style) for span in inside.spans if span.start < len(line)}
    assert first == {"$text", "$text-success 90%"}  # no call inside it...
    assert _styles(render.code(line))["print"] == "$text-accent"  # ...unlike the line highlighted alone


def test_a_unified_diff_is_coloured_line_by_line() -> None:
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n keep\n-old\n+new"
    body = render.clip_head(render.tool_result_body({"content": diff, "is_error": False}))
    assert body.plain == diff
    assert _styles(body) == {
        "--- a/x.py": "bold",
        "+++ b/x.py": "bold",
        "@@ -1,2 +1,2 @@": "$text-accent",
        "-old": "$text-error",
        "+new": "$text-success",
    }
    # an error is never read as a diff (its colour is the widget's), and text with a stray
    # `+` or `-` is not a diff without a hunk header
    assert render.clip_head(render.tool_result_body({"content": diff, "is_error": True})).spans == []
    assert render.clip_head(render.tool_result_body({"content": "-1\n+2"})).spans == []


def test_markdown_ish_prose() -> None:
    text = "# Plan\nuse `x` **now**, *not* later\n- one\n2. two\n> quoted\nplain_snake_case * 2"
    shown = render.markdown(text)
    assert shown.plain == "Plan\nuse x now, not later\n• one\n• two\n▎ quoted\nplain_snake_case * 2"
    styles = _styles(shown)
    assert styles["Plan"] == "bold $text-primary" and styles["x"] == "$text-accent"
    assert styles["now"] == "bold" and styles["not"] == "italic"
    assert "snake" not in "".join(styles)  # underscores and a lone `*` are left alone


def test_a_table_s_columns_line_up_under_a_bold_header_with_a_rule_for_its_dashes() -> None:
    text = "before\n| name | n |\n|------|--:|\n| **a** | 1 |\n| longer one | 200 |\nafter"
    shown = render.markdown(text)
    assert shown.plain.split("\n") == [
        "before",
        "name       │   n",
        "───────────┼────",
        "a          │   1",
        "longer one │ 200",
        "after",
    ]
    styles = _styles(shown)
    assert styles["name"] == "bold" and styles["a"] == "bold"


def test_a_table_takes_centring_escaped_pipes_wide_characters_and_ragged_rows() -> None:
    text = "| x | yyyyy |\n| :-: | --- |\n| a\\|b |\n| 漢 | c | extra |"
    assert render.markdown(text).plain.split("\n") == [
        " x  │ yyyyy │",
        "────┼───────┼──────",
        "a|b │       │",
        "漢  │ c     │ extra",
    ]


def test_pipes_with_no_dash_row_or_inside_a_fence_are_left_as_they_came() -> None:
    assert render.markdown("| a | b |\n| c | d |").plain == "| a | b |\n| c | d |"
    assert render.markdown("```\n| a |\n|---|\n```").plain == "| a |\n|---|"


def test_a_piece_is_not_settled_inside_a_table() -> None:
    table = "| a |\n|---|\n| 1 |\n| 2 |\n"
    assert render.settle_point("intro\n" + table, 2, 1000) == 6  # what is before it settles
    assert render.settle_point(table, 2, 1000) == 0  # it may still grow
    assert render.settle_point(table + "|", 2, 1000) == 0  # the next row, part come
    assert render.settle_point(table + "\nafter", 2, 1000) == len(table)  # it has ended: whole
    assert render.settle_point(table + "done", 2, 1000) == len(table)


def test_a_table_too_long_to_hold_open_is_cut_like_any_text() -> None:
    table = "| a |\n|---|\n" + "| 1 |\n" * 100
    assert render.settle_point(table, 2, 50) == len("| a |\n|---|\n")


def test_a_fenced_block_is_highlighted_and_its_fences_hidden() -> None:
    shown = render.markdown("look:\n```python\nimport os\n```\ndone")
    assert shown.plain == "look:\nimport os\ndone"
    assert _styles(shown).get("import", "").startswith("$")


def test_a_reply_can_be_drawn_in_pieces_split_at_any_line() -> None:
    """A streamed reply is settled into pieces; a piece that ends inside a fence hands the
    fence to the next one, so the code is still drawn as code."""
    text = "intro\n```python\na = 1\nb = 2\n```\nafter"
    lines = text.split("\n")
    whole = render.markdown(text)
    for cut in range(1, len(lines)):
        head, tail = "\n".join(lines[:cut]), "\n".join(lines[cut:])
        pieces = [render.markdown(head), render.markdown(tail, render.fence_after(head))]
        assert "\n".join(p.plain for p in pieces if p.plain) == whole.plain, cut
    assert render.fence_after("```py\nx = 1") == "py"
    assert render.fence_after("```\nx\n```") is None


def test_a_piece_settles_once_it_holds_enough_full_lines() -> None:
    assert render.settle_point("a\nb", 2, 100) == 0  # one full line: keep growing
    assert render.settle_point("a\nb\nc", 2, 100) == 4  # past the last full line
    assert render.settle_point("a\nb\n", 2, 100) == 4
    assert render.settle_point("a\nb\nc\nd", 2, 100) == 4  # never more than `limit` lines at once


def test_a_long_paragraph_settles_at_a_space_once_it_is_long_enough() -> None:
    words = "word " * 30  # 150 characters, no newline
    assert render.settle_point(words[:40], 24, 50) == 0  # short: keep growing
    assert render.settle_point(words, 24, 48) == 45  # after the last space before 48
    assert render.settle_point("intro\n" + words, 24, 50) == 6  # a line end before it wins
    assert render.settle_point("x" * 120, 24, 50) == 50  # no space at all: a hard cut


def test_usage_and_stops() -> None:
    usage = {"input_tokens": 1200, "output_tokens": 30, "cost_usd": 0.01}
    assert render.usage_line(usage) == "1,200 in · 30 out · $0.0100"
    cached = {"input_tokens": 6393, "output_tokens": 5, "cache_read_input_tokens": 6378, "cost_usd": 0.0007}
    assert render.usage_line(cached) == "6,393 in · 6,378 cached · 5 out · $0.0007"
    read = {"input_tokens": 8119, "output_tokens": 0, "cache_read_input_tokens": 8062, "cost_usd": 0.0009}
    started = read | {"partial": True}  # what was read, sent as the step started
    assert render.usage_line(started) == "8,119 in · 8,062 cached · output not counted · $0.0009 for input"
    rest = {"input_tokens": 0, "output_tokens": 150, "cost_usd": 0.0008}
    whole = render.usage_sum(started, rest)  # the output count came: the step is whole
    assert "partial" not in whole and render.usage_line(whole).endswith("150 out · $0.0017")
    assert render.usage_sum(started, started)["partial"] is True  # nothing brought it yet
    assert render.is_quiet_stop({"reason": "end_turn"})
    assert not render.is_quiet_stop({"reason": "interrupted"})
    assert render.stop_line({"reason": "interrupted"}) == "stopped: interrupted"


def test_a_usage_event_that_names_the_model_that_answered_renders_as_one_that_does_not() -> None:
    """The providers add `model` to their usage chunks, for the loop's step record (CONTRACTS.md:
    event): the ui shows and sums the counts, and nothing else."""
    usage = {"type": "usage", "input_tokens": 1200, "output_tokens": 30, "cost_usd": 0.01}
    named = usage | {"model": "claude-opus-5-5"}
    assert render.usage_line(named) == render.usage_line(usage) == "1,200 in · 30 out · $0.0100"
    started = {"type": "usage", "input_tokens": 8119, "cache_read_input_tokens": 8062, "partial": True}
    rest = {"type": "usage", "output_tokens": 150, "model": "claude-opus-5-5"}
    assert render.usage_sum(started | {"model": "claude-opus-5-5"}, rest) == render.usage_sum(started, rest)
    assert frame.add_usage(frame.Usage(), named) == frame.add_usage(frame.Usage(), usage)


def test_only_a_reload_or_a_failure_is_worth_a_note() -> None:
    assert render.lifecycle_line("active", "loop", None, seen=False) is None  # starting up
    assert render.lifecycle_line("active", "loop", None, seen=True) == "↻ loop reloaded"
    assert render.lifecycle_line("failed", "tools", "boom", seen=False) == "✗ tools failed: boom"
    assert render.lifecycle_line("bind", "loop", None, seen=True) is None


def test_an_approval_names_the_input_and_shows_its_code_whole() -> None:
    call = {"name": "python", "input": {"code": "a = 1\nb = 2"}}
    assert render.approval_title(call) == "Run this python code (2 lines)?"
    assert render.approval_lines(call) == ["a = 1", "b = 2"]
    empty = {"name": "python", "input": {"code": ""}}
    assert render.approval_title(empty) == "Run this python code (0 lines)?"
    assert render.approval_lines(empty) == []
    # a question about something other than an input (an extension to load) has its own title
    asked = {"name": "extension", "title": "Load extension todo, unjailed?", "input": {"code": "x = 1"}}
    assert render.approval_title(asked) == "Load extension todo, unjailed (1 line)?"
    assert render.approval_lines(asked) == ["x = 1"]


def test_a_sub_agent_s_approval_says_who_asks_and_a_session_row_is_not_one() -> None:
    call = {"name": "python", "input": {"code": "1"}, "agent": {"name": "general-1", "type": "general"}}
    assert render.approval_heading(call) == "Agent general-1 (general) asks:\nRun this python code (1 line)?"
    assert (
        render.approval_heading({"name": "python", "input": {"code": "1"}})
        == "Run this python code (1 line)?"
    )
    assert render.of_a_sub_agent("agents/general-1/loop") and render.of_a_sub_agent("agents/general-1")
    assert not render.of_a_sub_agent("agents") and not render.of_a_sub_agent("loop")


def test_an_approval_shows_a_call_as_its_tool_shows_it() -> None:
    """A tool's call carries how it is put to the person (`title`, `lines`, `language`), not
    necessarily any code: the modal shows those lines, highlighted in that language."""
    shown = {
        "name": "search",
        "input": {"query": "x"},
        "runs": "host",
        "title": "Call search with this input?",
        "lines": ["{", '  "query": "x"', "}"],
        "language": "json",
    }
    assert render.approval_title(shown) == "Call search with this input (3 lines)?"
    assert render.approval_lines(shown) == ["{", '  "query": "x"', "}"]
    assert render.approval_language(shown) == "json"
    assert render.approval_language({"input": {"code": "1"}}) == "python"


def test_the_jail_in_a_status_bar() -> None:
    graded = {"fs_write": "enforced", "network": "enforced", "fs_read": "best_effort", "limits": "unenforced"}
    assert render.jail_forms(True, graded) == (
        "jailed fs_write ✓ network ✓ fs_read ~",
        "jailed w✓ n✓ r~",
        "jailed w✓n✓r~",
        "jailed ✓✓~",
    )
    assert render.jail_forms(False, {"fs_write": "unenforced"})[0] == "unjailed fs_write ✗"
    assert render.jail_forms(False, {}) == ("unjailed",)
    assert (
        render.jail_forms(True, {"fs_write": "enforced", "env": "violated"})[0] == "jailed fs_write ✓ env !"
    )


def test_the_session_field_s_short_form_is_the_id_s_last_part_which_resume_takes() -> None:
    assert render.session_forms("20260923-011910-58d9") == ("20260923-011910-58d9", "58d9")
    resumed = render.session_forms("20260923-011910-58d9", resumed=True)
    assert resumed == ("20260923-011910-58d9 (resumed)", "58d9 ↻")
