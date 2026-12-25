"""`Recall` over a real auto memory directory and a transcript of the test's own: which files it
offers a chooser, that a memory is told at most once and a conversation at most so many bytes, and
that what was told is read back from the transcript alone."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

from memory_cordis_plugin import Recall, Topic, by_paths, by_words, recalled


class _Transcript:
    """A transcript's entries, and the two ways a telling reaches them."""

    def __init__(self) -> None:
        self.messages: list[Mapping[str, Any]] = []

    def with_message(self, told: str) -> None:
        self.messages.append({"role": "user", "content": "hi", "prefaces": [told] if told else []})

    def with_result(self, *told: str) -> None:
        asides = [each for each in told if each]
        self.messages.append({"role": "tool", "content": "x", "call_id": "1", "asides": asides})


class _Chooser:
    """A chooser that names `chosen` (every memory offered when it is None) and keeps what it was
    offered."""

    def __init__(self, chosen: Sequence[str] | None = None) -> None:
        self.chosen = chosen
        self.offered: list[list[Topic]] = []

    def by_words(self, message: str, memories: Sequence[Topic]) -> Sequence[str]:
        return self._named(memories)

    def by_paths(self, paths: Sequence[PurePath], memories: Sequence[Topic]) -> Sequence[str]:
        return self._named(memories)

    def _named(self, memories: Sequence[Topic]) -> Sequence[str]:
        self.offered.append(list(memories))
        return [memory["name"] for memory in memories] if self.chosen is None else self.chosen


class _Shipped:
    by_words = staticmethod(by_words)
    by_paths = staticmethod(by_paths)


def _memory(directory: Path, name: str, body: str = "", *, front: str = "description: d") -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"{name}.md").write_text(f"---\n{front}\n---\n{body or f'body of {name}'}\n")


def _sized(directory: Path, name: str, size: int) -> None:
    _memory(directory, name, "x" * size)


def _told(text: str) -> list[str]:
    """The names a telling tells, from its first line."""
    return text.split("\n")[0].removeprefix("Recalled from memory: ").split(", ") if text else []


def _recall(tmp_path: Path, chooser: Any = None, transcript: _Transcript | None = None) -> Recall:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    return Recall(tmp_path / "memory", project, chooser or _Chooser(), transcript or _Transcript())


def _call(tmp_path: Path, *paths: str) -> dict[str, Any]:
    touched = [str(tmp_path / "project" / path) for path in paths]
    return {"name": "python", "input": {}, "result": "", "touched": touched}


def test_a_message_is_told_the_memory_that_matches_it_with_its_text(tmp_path: Path) -> None:
    front = 'description: "How the service is released to staging"'
    _memory(tmp_path / "memory", "deploy-steps", "Run `make ship`.", front=front)
    _memory(tmp_path / "memory", "tabs", "Use tabs.")
    text = _recall(tmp_path, _Shipped()).preface({"message": "release the service to staging"})
    assert _told(text) == ["deploy-steps"] and "> Run `make ship`." in text and "tabs" not in text
    assert "description:" not in text


def test_a_call_is_told_the_memory_whose_paths_match_a_file_of_the_project_it_opened(
    tmp_path: Path,
) -> None:
    memory = tmp_path / "memory"
    _memory(memory, "api", front='description: d\npaths:\n  - "src/api/**/*.{ts,tsx}"')
    _memory(memory, "sql", front='description: d\npaths: "*.sql, docs/**"')
    _memory(memory, "none")
    recall = _recall(tmp_path, _Shipped())
    assert recall.aside(_call(tmp_path, "README.md")) == ""
    outside = {"touched": [str(tmp_path / "elsewhere" / "1.sql"), str(tmp_path / "1.sql")]}
    assert recall.aside(outside) == "" and recall.aside({"touched": []}) == "" and recall.aside({}) == ""
    assert _told(recall.aside(_call(tmp_path, "src/api/a/b.ts", "db/1.sql"))) == ["api", "sql"]


def test_a_chooser_is_offered_each_memory_s_name_description_and_paths_and_nothing_else_is_a_memory(
    tmp_path: Path,
) -> None:
    memory, outside = tmp_path / "memory", tmp_path / "outside"
    _memory(memory, "real", front='description: Kept\npaths:\n  - "src/**"')
    _memory(outside, "secret")
    (memory / "MEMORY.md").write_text("- [real](real.md): Kept\n")
    (memory / "linked.md").symlink_to(outside / "secret.md")
    os.link(outside / "secret.md", memory / "hard.md")
    (memory / "Not A Slug.md").write_text("x")
    (memory / "under_score.md").write_text("x")
    (memory / f"{'a' * 65}.md").write_text("x")
    (memory / "memory.txt").write_text("x")
    (memory / "empty.md").write_text("---\ndescription: nothing\n---\n\n")
    (memory / "a-directory.md").mkdir()
    _memory(memory / "below", "nested")
    chooser = _Chooser()
    text = _recall(tmp_path, chooser).preface({"message": "anything"})
    assert chooser.offered == [[{"name": "real", "description": "Kept", "paths": ("src/**",)}]]
    assert _told(text) == ["real"] and "secret" not in text


def test_a_name_the_chooser_invents_or_repeats_is_ignored_and_five_at_most_are_told(tmp_path: Path) -> None:
    for name in "abcdefg":
        _memory(tmp_path / "memory", name)
    chooser = _Chooser(["invented", "g", "g", "a", "../x", "b", "c", "d", "e", "f"])
    assert _told(_recall(tmp_path, chooser).preface({"message": "m"})) == ["g", "a", "b", "c", "d"]


def test_a_memory_is_told_once_by_words_then_path_and_by_two_calls_before_either_is_kept(
    tmp_path: Path,
) -> None:
    for name in ("said", "first", "second"):
        _memory(tmp_path / "memory", name, front='description: d\npaths: "src/**"')
    transcript = _Transcript()
    chooser = _Chooser(["said"])
    recall = _recall(tmp_path, chooser, transcript)
    message = recall.preface({"message": "m"})
    assert _told(message) == ["said"]
    transcript.with_message(message)
    chooser.chosen = ["said", "first"]
    one = recall.aside(_call(tmp_path, "src/a"))
    chooser.chosen = ["said", "first", "second"]
    two = recall.aside(_call(tmp_path, "src/a"))  # the transcript holds neither call's asides yet
    assert (_told(one), _told(two)) == (["first"], ["second"])
    assert [memory["name"] for memory in chooser.offered[-1]] == ["second"]
    transcript.with_result(one, two)
    assert recall.aside(_call(tmp_path, "src/a")) == ""
    assert _recall(tmp_path, _Chooser(), transcript).preface({"message": "m"}) == ""


def test_a_preface_the_transcript_never_kept_is_told_again(tmp_path: Path) -> None:
    _memory(tmp_path / "memory", "m")
    recall = _recall(tmp_path)
    assert _told(recall.preface({"message": "x"})) == _told(recall.preface({"message": "x"})) == ["m"]
    assert recall.preface({"message": ""}) == ""


def test_a_memory_is_read_as_it_is_now(tmp_path: Path) -> None:
    _memory(tmp_path / "memory", "m", "old")
    recall = _recall(tmp_path)
    _memory(tmp_path / "memory", "m", "new")
    assert "> new" in recall.preface({"message": "x"})


def test_a_directory_that_is_not_there_yet_tells_nothing(tmp_path: Path) -> None:
    chooser = _Chooser()
    recall = _recall(tmp_path, chooser)
    assert recall.preface({"message": "x y"}) == "" and recall.aside(_call(tmp_path, "a")) == ""
    assert chooser.offered == []


def test_a_conversation_is_told_60_kb_of_memory_and_a_resumed_one_has_spent_the_same(tmp_path: Path) -> None:
    memory = tmp_path / "memory"
    for n in range(14):
        _sized(memory, f"big-{n:02}", 4096)  # 57,344 bytes
    _sized(memory, "fits", 4000)  # 96 left
    _sized(memory, "too-big", 97)
    _sized(memory, "exact", 96)
    _sized(memory, "over", 1)
    transcript = _Transcript()
    chooser = _Chooser([])
    recall = _recall(tmp_path, chooser, transcript)
    names = [*(f"big-{n:02}" for n in range(14)), "fits", "too-big", "exact", "over"]
    for at in range(0, len(names), 5):
        chooser.chosen = names[at : at + 5]
        transcript.with_message(recall.preface({"message": "m"}))
    told, spent = recalled(transcript.messages)
    assert spent == 60 * 1024 and told == {*names} - {"too-big", "over"}
    again = _recall(tmp_path, _Chooser(), transcript)
    assert again.preface({"message": "m"}) == ""


def test_what_asides_told_and_the_transcript_does_not_hold_yet_counts_against_the_budget(
    tmp_path: Path,
) -> None:
    memory = tmp_path / "memory"
    for n in range(16):
        _sized(memory, f"m{n:02}", 4096)
    chooser = _Chooser()
    recall = _recall(tmp_path, chooser)
    told = [name for _ in range(4) for name in _told(recall.aside(_call(tmp_path, "a")))]
    assert told == [f"m{n:02}" for n in range(15)]  # the sixteenth does not fit
