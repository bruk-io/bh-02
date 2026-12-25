"""One model step's raw Anthropic stream events, folded into chunks (CONTRACTS.md: chunk).

Claude Code, run with `include_partial_messages`, hands each raw Messages API stream event
through as a `StreamEvent` whose `event` is the event as a plain dict (`message_start`,
`content_block_start`, `content_block_delta`, `content_block_stop`, `message_delta`,
`message_stop`). `Step` folds them, purely: text and thinking as they stream, a tool call once
its block ends, then usage, the API's own stop reason and the assistant message as received
(every block, thinking signatures included), which `agent:loop` keeps for replay. A step that
comes whole instead (Claude Code's fallback to a non-streamed request) is folded by `whole`.

A call whose arguments did not decode (or never began) when its block ended is held, with
everything after it, until the step's stop reason arrives (`message_delta`): only then is it a
call the step made, shown with its `error` for the loop to classify. Claude Code closes a
stream it will retry the same way, the open block then `message_stop`, but with no stop
reason (measured); what is held then was never said, and is never shown. A call that
decoded is shown at its block's end, not held: a JSON object cut off part-way never decodes,
so one that does was streamed whole.

Tool names come as Claude Code sent them to the API (`mcp__bh__python`): the chunk carries the
name the loop knows (`python`), the message keeps the name as sent, so a rebuilt Claude
Code session replays it unchanged.
"""

import json
import re
from collections.abc import Mapping
from typing import Any, Final

__all__ = ["SERVER", "Step", "cost_of", "plain_name", "visible"]

type Json = Mapping[str, Any]

SERVER: Final = "bh"  # the MCP server's name: Claude Code calls its tools `mcp__bh__<name>`
_PREFIX: Final = f"mcp__{SERVER}__"

# USD per million tokens: (input, output, cache read), Anthropic's first-party list prices
# (the claude-api reference, cached 2026-06-24). A cache write is 1.25x input for a 5-minute entry
# and 2x for a 1-hour one (https://platform.claude.com/docs/en/build-with-claude/prompt-caching,
# "Pricing", read 2026-12-25). On a
# subscription nothing is billed per token: this is what the step would cost on the API, which
# is what the status bar shows. A model not listed gets no `cost_usd` rather than a guessed one.
_PRICES: Final[Mapping[str, tuple[float, float, float]]] = {
    "claude-fable-5-1": (10.0, 50.0, 0.25),
    "claude-fable-5": (10.0, 50.0, 1.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-opus-4-7": (5.0, 25.0, 0.50),
    "claude-opus-4-6": (5.0, 25.0, 0.50),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30),
    "claude-haiku-4-5": (1.0, 5.0, 0.10),
}
_CACHE_WRITE: Final = 1.25  # a 5-minute entry's write, times the input price
_CACHE_WRITE_1H: Final = 2.0
# The count, within `cache_creation_input_tokens`, of the tokens written to 1-hour entries: only in
# usage whose API split (`cache_creation.ephemeral_1h_input_tokens`) was reported.
_WRITTEN_1H: Final = "cache_creation_1h_input_tokens"
_DATED: Final = re.compile(r"-\d{8}$")  # `claude-haiku-4-5-20251001` is priced as `claude-haiku-4-5`
_COUNTS: Final = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def plain_name(name: str) -> str:
    """`mcp__bh__python` as the loop knows it: `python`."""
    return name.removeprefix(_PREFIX)


def cost_of(model: str, usage: Json) -> float | None:
    """One step's cost in USD from its token counts, or None for a model the table does not list.

    `usage` carries the API's split: `input_tokens` (uncached), `cache_creation_input_tokens`,
    `cache_read_input_tokens`, `output_tokens`. Of the cache writes, those the API's split
    (`cache_creation`, or the usage chunk's `cache_creation_1h_input_tokens`) says went to 1-hour
    entries are priced as such, and the rest (all of them, with no split) as 5-minute ones. The exact
    id is looked up first, so `claude-opus-5-5` is never priced as `claude-opus-5`.
    """
    price = _PRICES.get(model) or _PRICES.get(_DATED.sub("", model))
    if price is None:
        return None
    base, out, read = price
    hour = _written_1h(usage) or 0
    total = (
        int(usage.get("input_tokens") or 0) * base
        + (int(usage.get("cache_creation_input_tokens") or 0) - hour) * base * _CACHE_WRITE
        + hour * base * _CACHE_WRITE_1H
        + int(usage.get("cache_read_input_tokens") or 0) * read
        + int(usage.get("output_tokens") or 0) * out
    )
    return total / 1_000_000


def _written_1h(usage: Json) -> int | None:
    """The tokens of `usage`'s cache writes that went to 1-hour entries, or None when it does not
    say: the API's `cache_creation` split, else the count a usage chunk carries."""
    split = usage.get("cache_creation")
    value = split.get("ephemeral_1h_input_tokens") if isinstance(split, Mapping) else usage.get(_WRITTEN_1H)
    return value if isinstance(value, int) else None


def _blank(block: Json) -> bool:
    """A text block with nothing but whitespace in it, which the API refuses (400) when sent
    back: a model can stream one (`"\\n\\n"`) before a tool call."""
    return block.get("type") == "text" and not str(block.get("text") or "").strip()


def visible(message: Json) -> bool:
    """Whether an assistant message says anything: a text block with more than whitespace."""
    return any(b.get("type") == "text" and not _blank(b) for b in message.get("content") or [])


class Step:
    """One streamed step, folded: the chunks each raw event carries, then the rest.

    Usage comes in two parts, each a `usage` chunk (CONTRACTS.md: the ui sums them): what the
    API reports at `message_start` (everything the model read, cached or not), marked
    `partial`, then at `finish` what the final counts add to it, output included. Each names
    the model id that answered (`model`, from `message_start`).
    `message_start`'s provisional output count is left out: the output is known only from the
    final `message_delta`, which a step the person stops never gets, so its usage stays
    `partial` rather than a precise-looking "1 out".
    """

    def __init__(self) -> None:
        self.id = ""  # the message's id (`message_start`)
        self.model = ""  # the model id the API answered with (`message_start`)
        self.stop: str | None = None
        self.ended = False  # `message_stop` seen
        self._blocks: dict[int, dict[str, Any]] = {}
        self._json: dict[int, list[str]] = {}
        self._usage: dict[str, int] = {}
        self._sent: dict[str, int] = {}  # what the usage chunks so far added up to
        self._bad: set[int] = set()  # tool_use blocks whose arguments did not decode
        self._held: list[dict[str, Any]] = []  # chunks from an incomplete call on, until a stop reason

    def take(self, event: Json) -> list[dict[str, Any]]:
        """Record one raw stream event; return the chunks it carries."""
        match event.get("type"):
            case "message_start":
                message = event.get("message") or {}
                self.id = str(message.get("id") or "")
                self.model = str(message.get("model") or "")
                self._count({k: v for k, v in (message.get("usage") or {}).items() if k != "output_tokens"})
                return self._used()
            case "content_block_start":
                block = dict(event.get("content_block") or {})
                index = int(event.get("index", 0))
                if block.get("type") == "tool_use":
                    block["input"] = {}
                    self._json[index] = []
                self._blocks[index] = block
                if block.get("type") == "text" and block.get("text"):
                    return self._hold([{"type": "text", "text": block["text"]}])
            case "content_block_delta":
                return self._hold(self._delta(int(event.get("index", 0)), event.get("delta") or {}))
            case "content_block_stop":
                index = int(event.get("index", 0))
                chunks = self._stopped(index)
                if chunks and (index in self._bad or not "".join(self._json.get(index, [])).strip()):
                    self._held.extend(chunks)  # incomplete: made only if a stop reason comes
                    return []
                return self._hold(chunks)
            case "message_delta":
                self.stop = (event.get("delta") or {}).get("stop_reason") or self.stop
                self._count(event.get("usage") or {})
                if self.stop is not None:
                    held, self._held = self._held, []
                    return held
            case "message_stop":
                self.ended = True
        return []

    def whole(self, message: Json) -> list[dict[str, Any]]:
        """Fold a step that came whole rather than streamed, as the Messages API returns one
        (`id`, `model`, `content`, `stop_reason`, `usage`), and end it; return the chunks its
        blocks carry. Its blocks replace any that streamed before the stream was given up on.
        Claude Code does this when a stream fails before a block completes: it asks again
        without streaming, and hands the answer over as one message (measured)."""
        self.id = str(message.get("id") or "")
        self.model = str(message.get("model") or self.model)
        self._blocks, self._json, self._bad, self._held = {}, {}, set(), []
        out: list[dict[str, Any]] = []
        for index, given in enumerate(message.get("content") or []):
            block = dict(given)
            self._blocks[index] = block
            match block.get("type"):
                case "text" if block.get("text"):
                    out.append({"type": "text", "text": str(block["text"])})
                case "thinking" if block.get("thinking"):
                    out.append({"type": "thinking", "text": str(block["thinking"])})
                case "tool_use":
                    self._json[index] = [json.dumps(block.get("input") or {})]
                    out.extend(self._stopped(index))
        self._count(message.get("usage") or {})
        self.stop = message.get("stop_reason") or self.stop
        self.ended = True
        return out

    def _hold(self, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """`chunks`, or none while an incomplete call is held: what follows it waits with it,
        so the chunks keep the stream's order."""
        if not self._held:
            return chunks
        self._held.extend(chunks)
        return []

    def _count(self, usage: Json) -> None:
        for key in _COUNTS:
            if isinstance(value := usage.get(key), int):
                self._usage[key] = value  # message_delta's counts are cumulative: the last one stands
        if (hour := _written_1h(usage)) is not None:
            self._usage[_WRITTEN_1H] = hour

    def _delta(self, index: int, delta: Json) -> list[dict[str, Any]]:
        block = self._blocks.get(index)
        if block is None:
            return []
        match delta.get("type"):
            case "text_delta":
                text = str(delta.get("text") or "")
                block["text"] = block.get("text", "") + text
                return [{"type": "text", "text": text}] if text else []
            case "thinking_delta":
                thinking = str(delta.get("thinking") or "")
                block["thinking"] = block.get("thinking", "") + thinking
                return [{"type": "thinking", "text": thinking}] if thinking else []
            case "signature_delta":
                block["signature"] = block.get("signature", "") + str(delta.get("signature") or "")
            case "input_json_delta":
                self._json.setdefault(index, []).append(str(delta.get("partial_json") or ""))
        return []

    def _stopped(self, index: int) -> list[dict[str, Any]]:
        block = self._blocks.get(index)
        if block is None or block.get("type") != "tool_use":
            return []
        raw = "".join(self._json.get(index, []))
        name = plain_name(str(block.get("name") or ""))
        chunk: dict[str, Any] = {"type": "tool_call", "id": block.get("id"), "name": name, "input": {}}
        try:
            decoded = json.loads(raw) if raw.strip() else {}
        except ValueError as error:
            chunk["error"] = f"the arguments are not valid JSON ({error})"
            self._bad.add(index)
            return [chunk]
        if not isinstance(decoded, dict):
            chunk["error"] = f"the arguments are a JSON {type(decoded).__name__}, not an object"
            self._bad.add(index)
            return [chunk]
        block["input"] = decoded
        chunk["input"] = decoded
        return [chunk]

    @property
    def message(self) -> dict[str, Any]:
        """The assistant message as received: every block but blank text, in order."""
        content = [block for _, block in sorted(self._blocks.items()) if not _blank(block)]
        return {"role": "assistant", "content": content}

    @property
    def calls(self) -> list[str]:
        """The ids of the tool calls this step made."""
        return [str(b.get("id")) for b in self.message["content"] if b.get("type") == "tool_use"]

    @property
    def undecodable(self) -> bool:
        """Whether a call's arguments did not decode."""
        return bool(self._bad)

    def finish(self) -> list[dict[str, Any]]:
        """The chunks that end the step: usage, the stop reason (when the API gave one), and the
        assistant message as received."""
        out = self._used()
        if self.stop is not None:
            out.append({"type": "stop", "reason": self.stop})
        out.append({"type": "message", "message": self.message})
        return out

    def _used(self) -> list[dict[str, Any]]:
        """A `usage` chunk for what the counts grew by since the last one, or none if nothing did."""
        grown = {key: value - self._sent.get(key, 0) for key, value in self._usage.items()}
        if not any(grown.values()):
            return []
        self._sent = dict(self._usage)
        used: dict[str, Any] = {
            "type": "usage",
            "input_tokens": sum(
                grown.get(k, 0)
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            ),
            "output_tokens": grown.get("output_tokens", 0),
            "cache_read_input_tokens": grown.get("cache_read_input_tokens", 0),
            "cache_creation_input_tokens": grown.get("cache_creation_input_tokens", 0),
        }
        if _WRITTEN_1H in self._usage:
            used[_WRITTEN_1H] = grown[_WRITTEN_1H]
        if "output_tokens" not in self._usage:
            used["partial"] = True  # the output count is still to come (CONTRACTS.md: usage)
        if self.model:
            used["model"] = self.model  # the id that answered, for the loop's step record
        if (cost := cost_of(self.model, grown)) is not None:
            used["cost_usd"] = cost
        return [used]
