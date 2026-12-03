"""Run the complete frozen S1 query set against one disposable, migrated native store."""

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
from tests.retrieval.q02 import PROTOCOL, ROOT, frozen, measure_queries, metrics, prepare_corpus
from tests.storage.fixtures import Database, postgres_database


async def measure(db):
    w, reader, index, names, documents = await prepare_corpus(db)
    data, judgements = frozen("judgements")
    assert documents == "5ab8960178f507e8a9bdebf38a6760c773e8be1437e1a0a0e5a273cccca7aa21"
    assert judgements == "b2f08aaa791fe4c1c2c688a27c7b35d8c721cdb960ccf8c4eec6b9c5cd22cf36"
    assert len(names) == 348 and len(data["queries"]) == 122
    rows = await measure_queries(w, reader, index, names, data["queries"])
    totals, differences = metrics(rows, data["queries"])
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True, encoding="utf-8"
    ).stdout.strip()
    return {
        "measured_commit": revision,
        "store": db.name,
        "protocol": PROTOCOL,
        "documents_sha256": documents,
        "judgements_sha256": judgements,
        "metrics": totals,
        "hybrid_minus_lexical": differences,
        "rows": rows,
    }


async def run(store, output):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    if store == "postgres":
        urls = tuple(
            make_url(os.environ[name]) for name in ("EAIEF_TEST_PG_ADMIN", "EAIEF_TEST_PG_APP")
        )
        async for db in postgres_database(urls, clock):
            report = await measure(db)
    else:
        with tempfile.TemporaryDirectory(prefix="eaief-q02-") as folder:
            engine = database_engine(URL.create("sqlite", database=str(Path(folder) / "s1.db")))
            try:
                await migrate(engine, "upgrade")
                report = await measure(Database("sqlite", SQLStore(engine, clock), engine, clock))
            finally:
                await engine.dispose()
    encoded = json.dumps(report, indent=2, sort_keys=True).encode("utf-8")
    if output.suffix == ".gz":
        encoded = gzip.compress(encoded, mtime=0)
    with output.open("xb") as file:
        file.write(encoded)
    print(json.dumps(report["metrics"], sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", choices=("sqlite", "postgres"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.store, args.output))
