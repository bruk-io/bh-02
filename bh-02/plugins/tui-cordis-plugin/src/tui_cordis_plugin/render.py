"""What a reply's events, a lifecycle change and a jail's grades say: pure.

Text for what is one line (a stop, usage, a note), `Content` for what has styled parts (a
reply's markdown, an input's highlighted code, a coloured diff). Every style is a theme token
(`$text-success`, ...), never a colour, so the theme decides how it looks; the widgets add a
CSS class per kind. Everything here is a function of its arguments (CONTRACTS.md: event), so
it is tested without an app.
"""

import re
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal, assert_never

from textual.content import Content
from textual.highlight import highlight

__all__ = [
    "Clip",
    "approval_language",
    "approval_lines",
    "approval_heading",
    "approval_title",
    "asked_by_a_sub_agent",
    "clip_head",
    "clip_label",
    "clip_rest",
    "code",
    "copied_line",
    "fence_after",
    "is_quiet_stop",
    "jail_forms",
    "keys_line",
    "lifecycle_line",
    "session_forms",
    "markdown",
    "newest_reply",
    "noted",
    "of_a_sub_agent",
    "settle_point",
    "stop_line",
    "tool_call_code",
    "tool_call_head",
    "tool_result_body",
    "usage_line",
    "usage_sum",
    "waiting_line",
    "working_line",
]

type Event = Mapping[str, Any]
# The language of the code fence a piece of streamed text ends inside, or None.
type Fence = str | None

_MAX_ARG = 60
# Arguments that are code, shown as a block rather than cut to a glance: an input's.
_BLOCKS = ("code",)
_MAX_CODE_LINES = 40
_MAX_RESULT_LINES = 12
_MAX_DIFF_LINES = 40
# Every provider's word for "the model finished on its own"; anything else is worth showing.
_QUIET_STOPS = frozenset({"answered", "end_turn", "stop", "success", "stop_sequence", "tool_use"})
_FAILURES = frozenset({"failed", "work-failed", "observe-failed", "teardown-error"})
# brig's grades, strongest first, as one glyph each (CONTRACTS.md: report); `violated` is a claim broken.
_GRADES = {"enforced": "✓", "best_effort": "~", "cooperative": "?", "unenforced": "✗", "violated": "!"}
# The axes worth a glance in a status bar; the rest are in `report()` for whoever asks.
_AXES = ("fs_write", "network", "fs_read", "env")
# Each axis as the one letter a shorter form of the jail's field keeps.
_INITIALS = {"fs_write": "w", "network": "n", "fs_read": "r", "env": "e"}

# Theme tokens, by what they mark.
_MUTED = "$text-muted"
_HEADING = "bold $text-primary"
_INLINE_CODE = "$text-accent"
_DIFF = {"+++": "bold", "---": "bold", "@@": "$text-accent", "+": "$text-success", "-": "$text-error"}

_OPEN_FENCE = re.compile(r"^\s*```\s*([\w+#.-]*)\s*$")
_CLOSE_FENCE = re.compile(r"^\s*```\s*$")
_HEADING_LINE = re.compile(r"^#{1,6}\s+(.*)$")
_BULLET = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")
_INLINE = re.compile(r"`([^`\n]+)`|\*\*([^*\n]+)\*\*|(?<![\w*])\*([^*\s][^*\n]*)\*(?![\w*])")
# A table: lines starting with `|` whose second is only dashes (with `:` for alignment).
_TABLE_LINE = re.compile(r"^\s*\|")
_TABLE_RULE = re.compile(r"^\s*\|(\s*:?-+:?\s*\|)*\s*:?-+:?\s*\|?\s*$")
_CELL_BREAK = re.compile(r"(?<!\\)\|")
# How many times `most` characters a table may hold a streaming piece open for.
_TABLE_ROOM = 4
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")


def markdown(text: str, fence: Fence = None) -> Content:
    """Streamed reply text as Content: headings, bullets, quotes, `code`, **bold**, *italic*,
    tables with their columns lined up, and fenced code blocks highlighted. Line breaks are kept
    as they came (no reflow, a table a line for a line), so a reply can be split at any line
    outside a table (`settle_point` keeps one whole) and drawn in pieces; `fence` is the fence
    the piece starts inside (see `fence_after`)."""
    parts: list[Content] = []
    block: list[str] = []
    lines = text.split("\n")
    drawn = 0  # lines before this one are drawn already, as a table
    for at, line in enumerate(lines):
        if at < drawn:
            continue
        if fence is not None:
            if _CLOSE_FENCE.match(line):
                parts.extend([code("\n".join(block), fence)] if block else [])
                block, fence = [], None
            else:
                block.append(line)
        elif match := _OPEN_FENCE.match(line):
            fence = match.group(1) or "text"
        elif _TABLE_LINE.match(line) and at + 1 < len(lines) and _TABLE_RULE.match(lines[at + 1]):
            drawn = at + 2
            while drawn < len(lines) and _TABLE_LINE.match(lines[drawn]):
                drawn += 1
            parts.extend(_table(lines[at], lines[at + 1], lines[at + 2 : drawn]))
        else:
            parts.append(_markdown_line(line))
    if fence is not None and block:
        parts.append(code("\n".join(block), fence))
    return Content("\n").join(parts)


def fence_after(text: str, fence: Fence = None) -> Fence:
    """The fence still open after `text`'s lines, given the one open before them."""
    for line in text.split("\n"):
        if fence is not None:
            fence = None if _CLOSE_FENCE.match(line) else fence
        elif match := _OPEN_FENCE.match(line):
            fence = match.group(1) or "text"
    return fence


def settle_point(text: str, limit: int, most: int) -> int:
    """Where a streaming piece of text can be closed, or 0 (keep growing it): where
    `_line_cut` says, moved so as not to split a table (lines starting with `|`), whose columns
    are as wide as all its rows. A table with text before it is left for the next piece; one
    at the head is kept until it ends, unless it is longer than `_TABLE_ROOM` times `most`
    characters: then it is cut like any text, and its later rows show as they were written."""
    if not (cut := _line_cut(text, limit, most)):
        return 0
    start, end, growing = _table_around(text, cut)
    if start is None:
        return cut
    if start:
        return start
    if end > most * _TABLE_ROOM:
        return cut
    return 0 if growing else end


def _table_around(text: str, cut: int) -> tuple[int | None, int, bool]:
    """The run of table lines that a cut at `cut` would split, as (where it starts, where it
    ends, whether it may still grow), or (None, 0, False) when it would split none. A cut at
    the end of a run splits it only while the run may grow."""
    start: int | None = None
    end = 0
    for line in text.splitlines(keepends=True):
        whole = line.endswith("\n")
        if _TABLE_LINE.match(line) or (start is not None and not whole and not line.strip()):
            start = end if start is None else start
        elif start is not None:
            if start < cut < end:
                return start, end, False
            start = None
        end += len(line)
    if start is not None and start < cut:
        return start, end, True
    return None, 0, False


def _line_cut(text: str, limit: int, most: int) -> int:
    """Where `text` would be cut were it prose, or 0 (too little to cut): past its
    `limit`-th full line once it holds that many; else, once it is longer than `most`
    characters with too few newlines (a long paragraph), at the last line end or space
    before `most` (a hard cut if there is neither). What is settled is drawn once and never
    again, and no piece is longer than `limit` lines or much longer than `most` characters, so
    a chunk re-draws a bounded piece however long the reply grows, however much comes at once,
    and whether or not it has newlines. A cut at a space ends a line there on screen."""
    end = -1
    for _ in range(limit):
        end = text.find("\n", end + 1)
        if end < 0:
            break
    else:
        return end + 1
    if len(text) <= most:
        return 0
    newline = text.rfind("\n", 0, most)
    if newline >= 0:
        return newline + 1
    space = text.rfind(" ", 0, most)
    return space + 1 if space > 0 else most


def code(source: str, language: str = "python") -> Content:
    """Source code, syntax-highlighted with the theme's colours (Textual's highlight tokens,
    which the theme resolves), as the chat view and the approval modal both draw it."""
    return highlight(source, language=language).rstrip("\n")


def tool_call_head(event: Event) -> str:
    """A tool call's name and its arguments cut to a glance, the code it carries left out."""
    name = str(event.get("name", "?"))
    input: Mapping[str, Any] = event.get("input") or {}
    block = _block_key(input)
    args = ", ".join(f"{k}={_short(v)}" for k, v in input.items() if k != block)
    return name if block is not None and not args else f"{name}({args})"


def tool_call_code(event: Event) -> Clip | None:
    """The code a tool call carries (an input's), cut to its first lines; else None."""
    input: Mapping[str, Any] = event.get("input") or {}
    block = _block_key(input)
    if block is None:
        return None
    body = str(input[block]).strip("\n").splitlines() or [""]
    return Clip("code", tuple(body), _MAX_CODE_LINES)


def tool_result_body(event: Event) -> Clip:
    """A tool's result, cut to a glance; a unified diff coloured line by line (and allowed
    more lines, since a diff is worth reading). An error's colour is the widget's to give."""
    body = str(event.get("content", "")).rstrip("\n").splitlines() or ["(no output)"]
    if not event.get("is_error") and any(_HUNK.match(line) for line in body):
        return Clip("diff", tuple(body), _MAX_DIFF_LINES)
    return Clip("text", tuple(body), _MAX_RESULT_LINES)


type _ClipKind = Literal["text", "diff", "code"]


@dataclass(frozen=True)
class Clip:
    """A block of lines cut to a glance: every line it has (`lines`, as `kind` says to draw
    them), and how many show while it is closed (`shown`). What is left out is drawn only when
    the person opens it (`clip_rest`), so a block nobody opens costs what its first lines do."""

    kind: _ClipKind
    lines: tuple[str, ...]
    shown: int

    @property
    def hidden(self) -> int:
        """How many lines closing it leaves out: none when it fits."""
        return max(0, len(self.lines) - self.shown)


def clip_head(clip: Clip) -> Content:
    """The lines a clip shows while it is closed."""
    return _drawn(clip.kind, clip.lines[: clip.shown])


def clip_rest(clip: Clip) -> Content:
    """The lines a clip leaves out, as they are in the whole: code is highlighted from its first
    line (a string that began above the cut goes on being one), so it is drawn whole and cut."""
    if clip.kind == "code":
        whole = _drawn(clip.kind, clip.lines).split("\n", allow_blank=True)
        return Content("\n").join(whole[clip.shown :])
    return _drawn(clip.kind, clip.lines[clip.shown :])


def clip_label(clip: Clip, *, opened: bool) -> str:
    """What the line that opens and closes a clip says: how many lines it leaves out, with the
    glyph of its state (`▶` closed, `▼` open, as a thinking block's)."""
    return f"{'▼' if opened else '▶'} {clip.hidden} more line{'' if clip.hidden == 1 else 's'}"


def _drawn(kind: _ClipKind, lines: tuple[str, ...]) -> Content:
    match kind:
        case "text":
            return Content("\n".join(lines))
        case "diff":
            return Content("\n").join(_diff_line(line) for line in lines)
        case "code":
            return code("\n".join(lines))
        case _ as unreachable:
            assert_never(unreachable)


def _markdown_line(line: str) -> Content:
    """One line of prose outside a fence."""
    if match := _HEADING_LINE.match(line):
        return Content.styled(match.group(1), _HEADING)
    if match := _BULLET.match(line):
        return Content.assemble(match.group(1), ("• ", _MUTED), _inline(match.group(2)))
    if match := _QUOTE.match(line):
        return Content.assemble(("▎ ", _MUTED), _inline(match.group(1)).stylize("italic"))
    return _inline(line)


def _table(header: str, rule: str, rows: list[str]) -> list[Content]:
    """A table's lines, one for each of its own: the cells padded to their column's width
    (aligned as `rule`'s colons say), the header bold and `rule` a line under it. A row with
    too few cells has empty ones; one with more than the header keeps them."""
    head, *body = [[_inline(cell) for cell in _cells(row)] for row in (header, *rows)]
    table = [[cell.stylize("bold") for cell in head], *body]
    columns = max(len(row) for row in table)
    widths = [max(row[n].cell_length for row in table if n < len(row)) for n in range(columns)]
    marks = _cells(rule)

    def line(row: list[Content]) -> Content:
        parts: list[Content | tuple[str, str]] = []
        for n, width in enumerate(widths):
            cell = row[n] if n < len(row) else Content()
            mark = marks[n] if n < len(marks) else ""
            spare = width - cell.cell_length
            left = 0 if not mark.endswith(":") else spare // 2 if mark.startswith(":") else spare
            if n:
                parts.append((" │ ", _MUTED))
            parts.extend([Content(" " * left), cell, Content(" " * (spare - left))])
        return Content.assemble(*parts).rstrip(" ")

    ruled = Content.styled("─┼─".join("─" * width for width in widths), _MUTED)
    return [line(table[0]), ruled, *(line(row) for row in table[1:])]


def _cells(row: str) -> list[str]:
    """A table line's cells, without the pipes around them; `\\|` is a pipe inside one."""
    cells = _CELL_BREAK.split(row.strip())[1:]
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _inline(text: str) -> Content:
    """`code`, **bold** and *italic* spans in a line; everything else as it is."""
    parts: list[str | tuple[str, str]] = []
    at = 0
    for match in _INLINE.finditer(text):
        parts.append(text[at : match.start()])
        quoted, bold, italic = match.groups()
        if quoted is not None:
            parts.append((quoted, _INLINE_CODE))
        elif bold is not None:
            parts.append((bold, "bold"))
        else:
            parts.append((italic, "italic"))
        at = match.end()
    parts.append(text[at:])
    return Content.assemble(*parts)


def _diff_line(line: str) -> Content:
    style = next((style for prefix, style in _DIFF.items() if line.startswith(prefix)), "")
    return Content.styled(line, style) if style else Content(line)


def _block_key(input: Mapping[str, Any]) -> str | None:
    return next((key for key in _BLOCKS if isinstance(input.get(key), str)), None)


def usage_line(event: Event) -> str:
    """Tokens in and out, how many of those in were read from the prompt cache (when any were),
    and the cost when the provider reports one. Usage still `partial` (a reply stopped before
    the provider counted its output) says the output is not counted, and its cost is the input's."""
    partial = bool(event.get("partial"))
    out = "output not counted" if partial else f"{int(event.get('output_tokens', 0)):,} out"
    parts = [f"{int(event.get('input_tokens', 0)):,} in", out]
    if cached := int(event.get("cache_read_input_tokens") or 0):
        parts.insert(1, f"{cached:,} cached")
    if (cost := event.get("cost_usd")) is not None:
        parts.append(f"${float(cost):.4f}" + (" for input" if partial else ""))
    return " · ".join(parts)


def usage_sum(shown: Event, more: Event) -> dict[str, Any]:
    """One model step's usage, when its provider sends it in parts (Anthropic: what was read as
    the step starts, then the rest as it ends): the counts added, and the cost when either has one."""
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    total: dict[str, Any] = {"type": "usage"} | {
        key: int(shown.get(key) or 0) + int(more.get(key) or 0) for key in keys
    }
    costs = [float(e["cost_usd"]) for e in (shown, more) if e.get("cost_usd") is not None]
    if costs:
        total["cost_usd"] = sum(costs)
    if shown.get("partial") and more.get("partial"):
        total["partial"] = True  # no part has brought the output count yet
    return total


def is_quiet_stop(event: Event) -> bool:
    """Whether a stop is the ordinary end of a step, which needs no line of its own."""
    return str(event.get("reason", "")) in _QUIET_STOPS


def stop_line(event: Event) -> str:
    """Why a step ended, when that was not the model simply finishing."""
    return f"stopped: {event.get('reason', '?')}"


def lifecycle_line(kind: str, row: str, error: str | None, seen: bool) -> str | None:
    """A change to the running composition worth a note, or None.

    `seen` is whether this row was already up once: the first time a row goes active is the
    program starting and says nothing; every time after is a reload. A failure always says
    what went wrong.
    """
    if kind in _FAILURES:
        return f"✗ {row} {kind}: {error or '?'}"
    if kind == "active" and seen:
        return f"↻ {row} reloaded"
    return None


# Where a sub-agent's rows run (CONTRACTS.md: output, `lifecycle`): `agents/NAME/ROW`, and the
# child's realm itself `agents/NAME`. Its rows coming and going are not the session's.
_SUB_AGENTS = "agents/"


def of_a_sub_agent(row: str) -> bool:
    """Whether a lifecycle event's row is one of a sub-agent's, which the ui does not show."""
    return row.startswith(_SUB_AGENTS)


def waiting_line(rows: Iterable[str]) -> str:
    """What a message typed while rows come back up says: that it waits, and for what."""
    named = sorted(rows)
    them = "it is" if len(named) == 1 else "they are"
    return f"⧗ waiting for {', '.join(named)} to start; this message is sent once {them} up"


def working_line(seconds: float) -> str:
    """What the screen says while a reply runs: that it is working, and for how long."""
    return f"Working · {_elapsed(seconds)}"


def _elapsed(seconds: float) -> str:
    """A time as the person reads it, whole seconds first and minutes once there are some:
    `7s`, `1m 05s`, `1h 02m` (the seconds are left out once there are hours)."""
    minutes, whole = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {whole:02d}s" if minutes else f"{whole}s"


@dataclass(frozen=True)
class _Hint:
    """One everyday key the screen names: what it does (`what`, also its place in the order they
    are given up in), and how that reads in full and in short (`^J newline`)."""

    what: str
    key: str
    does: str
    short_key: str
    short_does: str


# The keys the screen names, in the order it names them. Each is the key as the code binds it
# (Composer.on_key, BhApp.BINDINGS, Textual's own `ctrl+p`); a test presses every one of them.
_HINTS: tuple[_Hint, ...] = (
    _Hint("send", "Enter", "send", "↵", "send"),
    _Hint("new line", "Ctrl-J", "new line", "^J", "newline"),
    _Hint("stop", "Esc", "stop", "Esc", "stop"),
    _Hint("scroll", "PgUp/PgDn", "scroll", "PgUp/Dn", "scroll"),
    _Hint("history", "↑/↓", "history", "↑↓", "history"),
    _Hint("copy", "Ctrl-T", "copy reply", "^T", "copy"),
    _Hint("palette", "Ctrl-P", "palette", "^P", "palette"),
    _Hint("quit", "Ctrl-Q", "quit", "^Q", "quit"),
)
# What a line too narrow for all of them gives up, first to last: quit is never given up.
_GIVEN_UP = ("copy", "history", "scroll", "new line", "send", "palette", "stop")
_KEY = "bold $text-primary"


def keys_line(width: int) -> Content:
    """The everyday keys on one line of at most `width` cells, each key bold and its use after it
    (`Enter send  Ctrl-J new line  Esc stop ...`): in full when there is room, else with the keys
    as short as `^J` and the words shortened, else with fewer of them, the least everyday first
    (`_GIVEN_UP`), down to quit alone, which a narrower line crops. The first that fits is it."""
    line = Content("")
    for line in _key_lines():
        if line.cell_length <= width:
            return line
    return line


def _key_lines() -> Iterator[Content]:
    """Every form of the line, fullest first."""
    yield _hint_line(_HINTS, short=False, gap="  ")
    yield _hint_line(_HINTS, short=True, gap="  ")
    kept = _HINTS
    yield _hint_line(kept, short=True, gap=" ")
    for given_up in _GIVEN_UP:
        kept = tuple(hint for hint in kept if hint.what != given_up)
        yield _hint_line(kept, short=True, gap=" ")


def _hint_line(hints: tuple[_Hint, ...], *, short: bool, gap: str) -> Content:
    parts: list[str | tuple[str, str]] = []
    for hint in hints:
        key, does = (hint.short_key, hint.short_does) if short else (hint.key, hint.does)
        parts += [gap, (key, _KEY), f" {does}"] if parts else [(key, _KEY), f" {does}"]
    return Content.assemble(*parts)


def copied_line(text: str) -> str:
    """What copying `text` says, in one short line: how much went to the clipboard."""
    return f"Copied {len(text)} character{'' if len(text) == 1 else 's'}"


def newest_reply(blocks: Iterable[tuple[str, str]]) -> str | None:
    """The newest reply's text, from the chat view's blocks (a (kind, text) pair each, oldest
    first, the text of a `text` block as the model wrote it): every `text` block after the
    message it answers (a `user` block), in order, a blank line between, so a reply that stops
    for tool calls and goes on is whole. While the newest message has no text yet, the newest
    reply is the one before it. None when the model has said nothing."""
    said: list[str] = []
    for kind, text in reversed(list(blocks)):
        if kind == "user" and said:
            break
        if kind == "text" and text.strip():
            said.append(text.strip())
    return "\n\n".join(reversed(said)) or None


def approval_title(question: Event) -> str:
    """The question an approval asks, in one line, with how long what it shows is: the question's
    own `title` (a tool's call as its registration shows it, an extension to load), else run this
    code."""
    lines = approval_lines(question)
    size = f"{len(lines)} line{'s' if len(lines) != 1 else ''}"
    if title := str(question.get("title") or ""):
        stem = title.removesuffix("?")
        return f"{stem} ({size}){title[len(stem) :]}" if lines else title
    return f"Run this {question.get('name', '?')} code ({size})?"


def asked_by_a_sub_agent(question: Event) -> bool:
    """Whether a sub-agent asks (the question's `agent` names one: CONTRACTS.md, question). Ctrl-C
    never answers its question: the reply it stops withdraws its foreground child's, and a
    background child's stays queued."""
    agent = question.get("agent")
    return isinstance(agent, Mapping) and bool(agent.get("name"))


def approval_heading(question: Event) -> str:
    """The question an approval asks (`approval_title`), after who asks when a sub-agent does
    (the question's `agent`, its name and type: CONTRACTS.md, question)."""
    agent = question.get("agent")
    if isinstance(agent, Mapping) and asked_by_a_sub_agent(question):
        return f"Agent {agent.get('name')} ({agent.get('type', '?')}) asks:\n{approval_title(question)}"
    return approval_title(question)


def approval_lines(question: Event) -> list[str]:
    """What an approval shows, whole (nobody approves code unseen): the question's own `lines` (a
    tool's call as its registration shows it), else the code its input carries."""
    if isinstance(lines := question.get("lines"), list | tuple):
        return [str(line) for line in lines]
    input: Mapping[str, Any] = question.get("input") or {}
    return str(input.get("code") or "").strip("\n").splitlines()


def approval_language(question: Event) -> str:
    """The language an approval's lines are highlighted as: the question's `language`, else Python."""
    return str(question.get("language") or "python")


def jail_forms(confined: bool, report: Mapping[str, str]) -> tuple[str, ...]:
    """The confinement of a runner start, for a status bar, fullest form first: confined or not and a
    glyph per main axis, each axis named (`jailed fs_write ✓ network ✓`), then by its initial
    (`jailed w✓ n✓`), the initials run together (`jailed w✓n✓`), and the glyphs alone, in the
    axes' fixed order (`jailed ✓✓`). The status bar takes the first that fits."""
    head = "jailed" if confined else "unjailed"
    graded = [(axis, _GRADES.get(report[axis], "?")) for axis in _AXES if axis in report]
    if not graded:
        return (head,)
    initials = [f"{_INITIALS[axis]}{glyph}" for axis, glyph in graded]
    return (
        " ".join([head, *(f"{axis} {glyph}" for axis, glyph in graded)]),
        " ".join([head, *initials]),
        f"{head} {''.join(initials)}",
        f"{head} {''.join(glyph for _, glyph in graded)}",
    )


async def noted(text: str) -> AsyncIterator[Event]:
    """`text` as the one `note` event a reply would carry (CONTRACTS.md: event)."""
    yield {"type": "note", "text": text}


def session_forms(sid: str, *, resumed: bool = False) -> tuple[str, ...]:
    """A session's id for a status bar, fullest form first: the id (`(resumed)` after it on a
    resume), then its last part for a narrow bar (`58d9`, or `58d9 ↻`), which `--resume`
    takes too."""
    tail = sid.rsplit("-", 1)[-1]
    if resumed:
        return f"{sid} (resumed)", f"{tail} ↻"
    return sid, tail


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= _MAX_ARG else text[: _MAX_ARG - 1] + "…"
