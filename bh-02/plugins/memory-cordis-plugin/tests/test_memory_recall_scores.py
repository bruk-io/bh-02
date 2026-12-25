"""The shipped word chooser scored on a labelled set (`recall_set.toml`), and the plugin's README
held to what it scores: the precision, the recall and every message it gets wrong. There is no
pass mark: the numbers are for whoever decides whether to choose memories another way."""

import re
import tomllib
from collections.abc import Sequence
from pathlib import Path

from memory_cordis_plugin import Topic, by_words

_HERE = Path(__file__).resolve().parent
_SECTION = "### What the word chooser finds"
_NUMBERS = re.compile(r"precision (\d\.\d\d)\*\* and \*\*recall (\d\.\d\d)")
_ROW = re.compile(r"^\| `([^`]+)` \| ([^|]*) \| ([^|]*) \|$", re.MULTILINE)


def _scored() -> tuple[str, str, list[tuple[str, str, str]]]:
    """`by_words` over each message of the set, offered all its memories: the precision (of the
    memories recalled, those expected) and the recall (of those expected, the ones recalled) over
    every pair, to two decimals, and each message it got wrong, with the names it missed and the
    ones it should not have recalled."""
    labelled = tomllib.loads((_HERE / "recall_set.toml").read_text(encoding="utf-8"))
    memories: Sequence[Topic] = [
        {"name": each["name"], "description": each["description"], "paths": ()} for each in labelled["memory"]
    ]
    found = recalled = expected = 0
    wrongs: list[tuple[str, str, str]] = []
    for message in labelled["message"]:
        got, wanted = set(by_words(message["text"], memories)), set(message["recall"])
        assert wanted <= {memory["name"] for memory in memories}, message
        found, recalled, expected = found + len(got & wanted), recalled + len(got), expected + len(wanted)
        if got != wanted:
            wrongs.append((message["text"], ", ".join(sorted(wanted - got)), ", ".join(sorted(got - wanted))))
    return f"{found / recalled:.2f}", f"{found / expected:.2f}", wrongs


def test_the_set_is_large_enough_and_has_messages_that_need_no_memory() -> None:
    labelled = tomllib.loads((_HERE / "recall_set.toml").read_text(encoding="utf-8"))
    assert len(labelled["message"]) >= 30
    assert sum(not message["recall"] for message in labelled["message"]) >= 5


def test_the_readme_records_what_the_word_chooser_scores_on_the_set() -> None:
    readme = (_HERE.parent / "README.md").read_text(encoding="utf-8")
    section = readme.split(f"\n{_SECTION}\n", 1)[1].split("\n## ", 1)[0]
    precision, recall, wrongs = _scored()
    said = _NUMBERS.search(section)
    assert said is not None, "the README gives no 'precision N.NN** and **recall N.NN'"
    assert said.groups() == (precision, recall)
    assert [tuple(cell.strip() for cell in row) for row in _ROW.findall(section)] == wrongs
