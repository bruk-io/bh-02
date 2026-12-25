"""The checks a component makes of what it is handed: a value's shape, a configuration's fields."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import pytest

from cordis_helpers import configured, require


@runtime_checkable
class Replies(Protocol):
    def reply(self) -> str: ...

    def close(self) -> None: ...


class Unchecked(Protocol):
    def reply(self) -> str: ...


@dataclass(frozen=True)
class Settings:
    path: str
    wait: int = 30


class Both:
    def reply(self) -> str:
        return ""

    def close(self) -> None:
        return None


def test_a_value_of_the_contract_comes_back_as_it_is() -> None:
    value = Both()
    assert require(value, Replies, "chat: loop") is value


def test_a_value_of_the_wrong_shape_is_refused_naming_what_it_lacks() -> None:
    with pytest.raises(TypeError, match="^chat: loop is bound to a str, which is missing close, reply$"):
        require("not a loop", Replies, "chat: loop")
    with pytest.raises(TypeError, match="^x: y is bound to a str, which is not an instance of int$"):
        require("1", int, "x: y")


def test_a_protocol_that_cannot_be_checked_says_to_decorate_it() -> None:
    with pytest.raises(TypeError, match="chat: loop: Unchecked cannot be a contract.*runtime_checkable"):
        require(Both(), Unchecked, "chat: loop")


def test_a_configuration_is_built_from_its_fields_or_kept_when_already_one() -> None:
    assert configured({"path": "p"}, Settings, "row") == Settings("p", 30)
    made = Settings("q", 1)
    assert configured(made, Settings, "row") is made


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        ({"path": "p", "nope": 1}, "row: invalid config for Settings: .*'nope'"),
        (None, "row: invalid config for Settings: .*'path'"),
        ("p", "row: config must be a Settings, got str"),
    ],
)
def test_a_wrong_configuration_names_the_component(raw: object, said: str) -> None:
    with pytest.raises(TypeError, match=said):
        configured(raw, Settings, "row")
