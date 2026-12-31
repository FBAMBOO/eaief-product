"""One trusted statement, bound values and a separately provisioned target database."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from pydantic import JsonValue
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from eaief.adapters.storage.connection import dispose_engine, driver_module
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError, StorageError
from eaief.ports.tool_dispatch import ToolHandoff, ToolOutcomeUnknown

from .base import BoundTool, arguments, operation


def identity(url: URL) -> str:
    """Resolve the database identity or reject an ambiguous or unsupported URL."""
    if not url.database or url.query:
        raise ConfigurationError("Choose an explicit database without URL overrides.")
    if url.drivername == "sqlite+aiosqlite":
        return str(Path(url.database).resolve())
    if url.drivername == "postgresql+asyncpg":
        return url.database
    raise ConfigurationError("Choose a supported async database.")


@dataclass(frozen=True, kw_only=True)
class SQLTool(BoundTool):
    """Execute one declared statement and refuse an unpinned or aliased store target."""

    statements: Mapping[str, str]
    store_database: str
    target_database: str

    def __post_init__(self) -> None:
        self.check_operations(self.statements)
        if (
            not self.store_database
            or not self.target_database
            or self.store_database == self.target_database
        ):
            raise ConfigurationError("A different target database is required.")
        for sql in self.statements.values():
            if (
                not sql.strip()
                or ";" in sql
                or not {"key", "fence"} <= set(text(sql).compile().params)
            ):
                raise ConfigurationError("Declare one statement with bound key and fence.")
        object.__setattr__(self, "statements", MappingProxyType(dict(self.statements)))

    async def _exchange(self, hand: ToolHandoff) -> JsonValue:
        url = make_url(hand.credentials["database"].get_secret_value())
        if identity(url) != self.target_database:
            raise ToolOutcomeUnknown()
        if url.drivername == "sqlite+aiosqlite":
            target, store = Path(self.target_database), Path(self.store_database)
            if target == store.resolve() or (
                target.exists() and store.exists() and target.samefile(store)
            ):
                raise ToolOutcomeUnknown()
        engine = create_async_engine(
            url, poolclass=NullPool, hide_parameters=True, **driver_module(url)
        )
        params = arguments(hand)
        params["parameters"] = canonical_json(params["parameters"]).decode()
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(self.statements[operation(hand)]), params)
                value = result.scalar_one_or_none() if result.returns_rows else None
        finally:
            try:
                await dispose_engine(engine)
            except StorageError:
                raise ToolOutcomeUnknown() from None
        return None if value is None else cast(JsonValue, json.loads(value))
