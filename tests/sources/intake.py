"""An independent byte oracle and local live inputs for the four AC-02 source kinds."""

from sqlalchemy import select

from eaief.adapters.storage.schema import outbox
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject, Tombstone
from eaief.ports import transaction
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate
from tests.policy.examples import permit
from tests.security.test_source_http import PUBLIC, Route, response
from tests.sources.connectors import (
    FIRST,
    FIRST_ROWS,
    SECOND,
    SECOND_ROWS,
    SQL_OPTIONS,
    Provider,
    commit,
    git,
    sql_oracle,
    sqlite_rows,
    wire_page,
    write_files,
)


async def input_source(world, tmp_path, monkeypatch, name):
    await world.install(permit("*"))
    root = tmp_path / "observations"
    root.mkdir()
    providers, refs = {}, {}
    first = {k: v.encode() for k, v in FIRST.items()}
    second = {k: v.encode() for k, v in SECOND.items()}
    if name == "http":
        route = Route(monkeypatch)
        monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
        route.answers = [(PUBLIC,)] * 16
        route.replies = [response(wire_page(FIRST)) for _ in range(3)]
        options = {"url": "https://workshop.invalid/notices", "allow_hosts": ["workshop.invalid"]}
    elif name == "filesystem":
        write_files(root, FIRST)
        options = {"root": str(root)}
    elif name == "git":
        git(root, "init")
        options = {"root": str(root), "commit": commit(root, FIRST)}
    else:
        # The SQL source and the store are independent databases.
        sql = root / "observations.sqlite"
        sqlite_rows(sql, FIRST_ROWS)
        first, second = sql_oracle(FIRST_ROWS), sql_oracle(SECOND_ROWS)
        options = SQL_OPTIONS
        refs = {"database": "secret://fixture/reader"}
        providers = {"fixture": Provider("sqlite:///" + str(sql))}
    sources = Sources(world.service, providers)
    target = await activate(world, sources, name, options, refs)

    async def advance():
        if name == "git":
            return await sources.configure(
                world.request(),
                target,
                JsonObject(options | {"commit": commit(root, SECOND)}),
                refs,
            )
        if name == "filesystem":
            write_files(root, SECOND)
        elif name == "sql":
            sqlite_rows(sql, SECOND_ROWS)
        else:
            route.replies.extend(response(wire_page(SECOND)) for _ in range(2))
        return target

    return Ingestion(sources), target, first, second, advance


async def rows(world):
    async with transaction(world.database.store, world.ctx, False) as unit:
        repo = await unit.repository(InformationObject)
        heads = await repo.list()
        histories = {obj.provenance.locator: await repo.history(obj.id) for obj in heads}
        deleted = await (await unit.repository(Tombstone)).list()
        events = (
            (await unit.scope.db.execute(select(outbox).order_by(outbox.c.event_id)))
            .mappings()
            .all()
        )
        return (
            histories,
            deleted,
            [row["event_id"] for row in events if str(row["subject"]).startswith("obj_")],
        )


def pin(snapshot):
    return Ref("other_registered", snapshot.id, 1, snapshot.tenant)
