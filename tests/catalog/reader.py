"""An independent catalogue process with its own pool, policy engine and controllable clock."""

import json
import sys
from datetime import datetime

import anyio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import EAIEFError
from eaief.services.catalog import Catalogue
from eaief.services.policy import Enforcement
from eaief.services.sources import Sources
from tests.storage.examples import context


def reply(message: str) -> None:
    """Emit one UTF-8 frame terminated by a single LF on the parent process pipe."""
    stream = sys.stdout.buffer
    stream.write(message.encode("utf-8") + b"\n")
    stream.flush()


async def main():
    sys.stdin.reconfigure(encoding="utf-8")
    data = json.loads(sys.stdin.readline())
    engine = (
        create_async_engine(
            data["dsn"], connect_args={"server_settings": {"search_path": data["schema"]}}
        )
        if "schema" in data
        else database_engine(data["dsn"])
    )
    clock = ControllableClock(datetime.fromisoformat(data["at"]))
    policy = Enforcement(SQLStore(engine, clock), clock, lambda: BuiltinEngine(clock))
    catalogue = Catalogue(Sources(policy, {}))
    caller = context(data["tenant"], data["principal"])
    pending = False

    def on_lock(conn, cursor, stmt, args, execution, many):
        nonlocal pending
        if pending and ("pg_advisory_xact_lock" in stmt or stmt == "BEGIN IMMEDIATE"):
            pending = False
            reply("locking")

    event.listen(engine.sync_engine, "before_cursor_execute", on_lock)
    reply("ready")
    try:
        for raw in sys.stdin:
            query = json.loads(raw)
            clock.set(datetime.fromisoformat(query["instant"]))
            pending = query["observe_lock"]
            try:
                out = await catalogue.resolve(
                    caller, "kiln", "inspection", datetime.fromisoformat(data["at"]), clock.now()
                )
                reply(out.model_dump_json())
            except EAIEFError as error:
                reply(json.dumps({"error": error.code}))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    anyio.run(main)
