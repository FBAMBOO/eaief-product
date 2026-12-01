"""Supply the archived DDL and owned SQLite handles to the original reviewed fixtures."""
from contextlib import closing, contextmanager
from pathlib import Path
import runpy
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace


@contextmanager
def source_connection(database):
    # The frozen provider uses only 'with sqlite3.connect(path) as db'. Give that
    # lifetime both its normal commit/rollback semantics and deterministic close.
    with closing(sqlite3.connect(database)) as connection, connection:
        yield connection


def bind_source_connections(fixture):
    # Replace only this historic fixture's local dependency, not the sqlite3 module.
    fixture.sqlite3 = SimpleNamespace(connect=source_connection)


def prepare_checkpoint(root, env, proposal):
    # The frozen fixture takes a root only to read the two DDL scripts. Its actual
    # workflow, credentials, live source connection and business record remain unchanged.
    original = runpy.run_path(str(root/"tests/agent/workflow_fixture.py"))["prepare_checkpoint"]
    with TemporaryDirectory(prefix="eaief-reviewed-workflow-") as temp:
        selected = Path(temp)
        audit = selected/"src/eaief/audit/001_transactional_events.sql"
        short_task = selected/"src/eaief/workflow/001_short_task.sql"
        audit.parent.mkdir(parents=True)
        short_task.parent.mkdir(parents=True)
        shutil.copyfile(root/"src/eaief/audit/reviewed_transactional_events.sql", audit)
        shutil.copyfile(root/"src/eaief/workflow/001_short_task.sql", short_task)
        return original(selected, env, proposal)

