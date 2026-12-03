"""Read the fixture's actual SQLite application connection in a separate probe process."""

import json
import os
import sqlite3
import tempfile
from pathlib import Path
from threading import current_thread

import pytest

from tests.storage.examples import context


@pytest.mark.anyio
async def test_fixture_configuration(database):
    store = database.store
    unit = await store.begin(context("synthetic-workshop", "synthetic-curator"), write=False)
    try:
        db = unit.scope.db
        config = {}
        for key in (
            "journal_mode",
            "synchronous",
            "wal_autocheckpoint",
            "busy_timeout",
            "page_size",
            "foreign_keys",
            "journal_size_limit",
        ):
            config[key] = (await db.exec_driver_sql("PRAGMA " + key)).scalar_one()
        path = Path((await db.exec_driver_sql("PRAGMA database_list")).first()[2])
        driver = (await db.get_raw_connection()).driver_connection
        worker = await driver._execute(lambda: current_thread().name)
        config.update(
            sqlite=sqlite3.sqlite_version,
            db=str(path),
            temp=tempfile.gettempdir(),
            wal_exists=Path(str(path) + "-wal").exists(),
            shm_exists=Path(str(path) + "-shm").exists(),
            worker=worker,
            temp_env=os.environ.get("RUNNER_TEMP"),
        )
        output = Path(os.environ["R42_RESULTS"])
        output.mkdir(parents=True, exist_ok=True)
        (output / "config.json").write_text(json.dumps(config), encoding="utf-8")
        print(json.dumps(config))
    finally:
        await unit.rollback()
