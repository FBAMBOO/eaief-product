"""Installed context strategies operate only on immutable items and their original text."""

from typing import Literal, Protocol, runtime_checkable

from eaief.model import ContextItem


@runtime_checkable
class ContextOrdering(Protocol):
    def key(self, item: ContextItem) -> tuple[str, ...]: ...


@runtime_checkable
class ContextCompression(Protocol):
    lossless: bool
    derivation: Literal["identity", "prefix"]
    maximum_chars: int | None

    def apply(self, text: str) -> str: ...
