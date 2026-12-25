"""TOML layers: how rows patch, what a layer may hold, and that writing one reads back."""

from pathlib import Path
from typing import Any

import pytest

from cordis.composition import Entry
from cordis_helpers import Row, compose, format_layer, parse_layer, read_layer

BASE = """
[[plugin]]
id = "subprocess"
use = "git_plugin:subprocess"
config = { reply = "clean\\n" }

[[plugin]]
id = "git"
use = "git_plugin:git"

[[plugin]]
id = "git_tools"
use = "git_plugin:git_tools"
"""


def test_a_patch_replaces_a_rows_whole_config_and_keeps_order() -> None:
    base = [Row("a", "m:a", {"x": 1, "y": 2}), Row("b", "m:b")]
    patch = [Row("b", disabled=True), Row("a", config={"x": 9}), Row("c", "m:c")]
    entries = compose([base, patch])
    assert [e.id for e in entries] == ["a", "b", "c"]
    assert entries[0] == Entry("a", "m:a", config={"x": 9})  # replaced whole: y is gone
    assert entries[1].disabled is True
    assert entries[2] == Entry("c", "m:c", config={})


def test_a_row_that_inserts_must_say_what_to_mount() -> None:
    with pytest.raises(ValueError, match="no `use`"):
        compose([[Row("a")]])


def test_a_layer_is_rows() -> None:
    rows = parse_layer(BASE)
    assert [r.id for r in rows] == ["subprocess", "git", "git_tools"]
    assert rows[0] == Row("subprocess", "git_plugin:subprocess", {"reply": "clean\n"})
    assert rows[1] == Row("git", "git_plugin:git")  # config and disabled left out stay None
    assert parse_layer("") == []


def test_a_layer_rejects_unknown_fields() -> None:
    with pytest.raises(ValueError, match=r"here: row 'a' has unknown fields \['name'\]"):
        parse_layer('[[plugin]]\nid = "a"\nuse = "m:a"\nname = "nope"\n', "here")


def test_a_layer_file_is_named_in_its_errors(tmp_path: Path) -> None:
    path = tmp_path / "l.toml"
    path.write_text('[[plugin]]\nid = "a"\nuse = "m:a"\nname = "nope"\n')
    with pytest.raises(ValueError, match="l.toml: row 'a'"):
        read_layer(path)


def test_format_layer_is_parse_layer_s_inverse() -> None:
    rows = [
        Row("llm", "provider:model", {"model": "haiku", "session_file": '/tmp/a "b"/c'}),
        Row("jail", "kernel:unjailed"),
        Row("approve", disabled=True),
        Row("x", "p:c", {"n": 3, "on": False, "names": ["a", "b"], "nested": {"k": 1.5}}),
    ]
    text = format_layer(rows, header="written by a test\nsecond line")
    assert text.startswith("# written by a test\n# second line\n")
    assert parse_layer(text) == rows
    with pytest.raises(TypeError, match="can't hold a object"):
        format_layer([Row("bad", "p:c", {"thing": object()})])


_LLAMA = "\U0001f999"  # above U+FFFF: one scalar value, two UTF-16 code units


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(Row(f"a{_LLAMA}"), id="row id"),
        pytest.param(Row("a", f"m{_LLAMA}:c"), id="use"),
        pytest.param(Row("a", "m:c", {"k": f"v{_LLAMA}"}), id="config value"),
        pytest.param(Row("a", "m:c", {"k": ["x", f"v{_LLAMA}"]}), id="config value in a list"),
        pytest.param(Row("a", "m:c", {"t": {"k": f"v{_LLAMA}"}}), id="config value in a table"),
        pytest.param(Row("a", "m:c", {f"k{_LLAMA}": 1}), id="config key"),
        pytest.param(
            Row("a", "m:c", {"t": {f"k{_LLAMA}": [{_LLAMA: _LLAMA}]}}), id="key in a table, in a list"
        ),
    ],
)
def test_format_layer_round_trips_a_character_above_u_ffff(row: Row) -> None:
    """json.dumps wrote it as a surrogate pair, which TOML refuses in an escape (tomllib: "Escaped
    character is not a Unicode scalar value"): a model name typed or passed to --model could make
    the layer the loader reads next unreadable."""
    assert parse_layer(format_layer([row])) == [row]


def test_format_layer_escapes_what_a_toml_string_may_not_hold_raw() -> None:
    """Control characters (TOML forbids them raw in a basic string) are escaped, and so is every
    character outside printable ASCII, so the text is ASCII whatever encoding it is written with."""
    nasty = 'q"b\\ \x00\x07\x08\t\n\x0c\r\x1b\x7f \x85   \xe9 \uffff \U00010000 \U0010ffff'
    text = format_layer([Row("a", "m:c", {"k": nasty})])
    assert all(c == "\n" or " " <= c <= "~" for c in text)
    assert parse_layer(text)[0].config == {"k": nasty}


@pytest.mark.parametrize("config", [{"k": "x\udcff"}, {"x\ud83e": 1}], ids=["value", "key"])
def test_format_layer_refuses_a_lone_surrogate_and_says_what_to_do(config: dict[str, Any]) -> None:
    """No TOML string holds half a character (bytes that are not UTF-8 decode to one): refused
    where it is written, not written as a layer the loader can't read."""
    with pytest.raises(ValueError, match=r"half of a character.*write it in UTF-8"):
        format_layer([Row("a", "m:c", config)])


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (
            '[plugin]\nid = "a"\n',
            r"here: 'plugin' is one table \(\[plugin\], single brackets\); write each row",
        ),
        ('plugin = ["a"]\n', r"here: 'plugin' is an array of values"),
        ("plugin = 3\n", r"here: 'plugin' is a number \(3\)"),
        (
            '[[plugin]]\nid = "a"\nconfig = "x"\n',
            r"here: row 'a': 'config' is a string \(\"x\"\); it must be a table",
        ),
        ('[[plugin]]\nid = "a"\nuse = 3\n', r"here: row 'a': 'use' is a number \(3\); it must be a string"),
        ("[[plugin]]\nid = 3\n", r"here: row '\?': 'id' is a number \(3\); it must be a string"),
        ('[[plugin]]\nuse = "x:y"\n', r"here: a \[\[plugin\]\] row \(use = \"x:y\"\) has no 'id'; add id = "),
        ("[[plugin]]\ndisabled = true\n", r"here: a \[\[plugin\]\] row has no 'id'; add id = "),
        (
            '[[plugin]]\nid = "a"\ndisabled = "no"\n',
            r"here: row 'a': 'disabled' is a string \(\"no\"\); it must be true or false",
        ),
    ],
)
def test_a_layer_whose_fields_are_the_wrong_toml_says_what_to_write(text: str, said: str) -> None:
    with pytest.raises(ValueError, match=said):
        parse_layer(text, "here")
