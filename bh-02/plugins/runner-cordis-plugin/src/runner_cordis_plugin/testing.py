"""What a test of these rows uses: the type of the `brought_up` fixture (`tests/conftest.py`)."""

from collections.abc import Awaitable, Callable
from typing import Any

__all__ = ["BroughtUp"]

# row, the key it provides, the values of the keys it reads, its config -> what it bound
type BroughtUp = Callable[..., Awaitable[Any]]
