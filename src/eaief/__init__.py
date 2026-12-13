"""EAIEF evidence and governance framework."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .engine.runtime import Engine as Engine


def __getattr__(name: str) -> object:
    if name == "Engine":
        from .engine.runtime import Engine

        return Engine
    raise AttributeError(name)
