"""Run a frozen judged query set once against one disposable, migrated native store."""

import argparse
import asyncio
import gzip
import json
import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.engine import URL, make_url

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.kernel.clock import ControllableClock
from tests.retrieval.q02 import (
    EDITIONS,
    PROTOCOL,
    ROOT,
    frozen,
    measure_queries,
    metrics,
    prepare_corpus,
)
from tests.storage.fixtures import Database, postgres_database


async def measure(db, edition, tie):
    w, reader, index, names, documents = await prepare_corpus(db, edition, fusion_tie=tie)
    data, judgements = frozen("judgements", edition)
    if edition == "s1":
        assert documents == "5ab8960178f507e8a9bdebf38a6760c773e8be1437e1a0a0e5a273cccca7aa21"
        assert judgements == "b2f08aaa791fe4c1c2c688a27c7b35d8c721cdb960ccf8c4eec6b9c5cd22cf36"
    else:
        expected = frozen("manifest", edition)[0]["files"]
        assert documents == expected["documents.json"] and judgements == expected["judgements.json"]
    assert len(names) == 348 and len(data["queries"]) == 122
    rows = await measure_queries(w, reader, index, names, data["queries"], include_scores=True)
    totals, differences = metrics(rows, data["queries"])
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True, encoding="utf-8"
    ).stdout.strip()
    return {
        "measured_commit": revision,
        "edition": edition,
        "fusion_tie": index.fusion_tie,
        "store": db.name,
        "protocol": PROTOCOL,
        "documents_sha256": documents,
        "judgements_sha256": judgements,
        "metrics": totals,
        "hybrid_minus_lexical": differences,
        "rows": rows,
    }


async def run(store, edition, tie):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    if store == "postgres":
        urls = tuple(
            make_url(os.environ[name]) for name in ("EAIEF_TEST_PG_ADMIN", "EAIEF_TEST_PG_APP")
        )
        async for db in postgres_database(urls, clock):
            report = await measure(db, edition, tie)
            async with db.admin.connect() as connection:
                report["server_version"] = (
                    await connection.exec_driver_sql("SHOW server_version")
                ).scalar_one()
    else:
        with tempfile.TemporaryDirectory(prefix="eaief-q02-") as folder:
            engine = database_engine(URL.create("sqlite", database=str(Path(folder) / "s1.db")))
            try:
                await migrate(engine, "upgrade")
                report = await measure(
                    Database("sqlite", SQLStore(engine, clock), engine, clock), edition, tie
                )
                async with engine.connect() as connection:
                    report["server_version"] = (
                        await connection.exec_driver_sql("SELECT sqlite_version()")
                    ).scalar_one()
            finally:
                await engine.dispose()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", choices=("sqlite", "postgres"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--edition", choices=tuple(EDITIONS), default="s1")
    parser.add_argument("--fusion-tie", choices=("lexical-first", "vector-first", "identifier"))
    args = parser.parse_args()
    with args.output.open("xb") as file:
        report = asyncio.run(run(args.store, args.edition, args.fusion_tie))
        encoded = json.dumps(report, indent=2, sort_keys=True).encode("utf-8")
        file.write(gzip.compress(encoded, mtime=0) if args.output.suffix == ".gz" else encoded)
    print(json.dumps(report["metrics"], sort_keys=True))
