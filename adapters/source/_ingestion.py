"""Bounded source adapters and atomic projection for a synthetic, tenant-scoped event feed."""
import json
from contextlib import closing
import sqlite3
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request


def visible_events(events, tenant, after):
    return [row for row in events if row["tenant"] == tenant and row["cursor"] > after]


class FileFeed:
    def __init__(self, path):
        self.path = path

    def read(self, tenant, after):
        return visible_events(json.loads(self.path.read_bytes()), tenant, after)


class SQLFeed:
    def __init__(self, path):
        self.path = path

    def read(self, tenant, after):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT cursor, tenant, id, version, kind, value FROM changes "
                "WHERE tenant=? AND cursor>? ORDER BY cursor", (tenant, after))
            return [dict(row) for row in rows]


class LoopbackFeed:
    def __init__(self, port, token):
        self.endpoint = f"http://127.0.0.1:{port}/changes"
        self.token = token

    def read(self, tenant, after):
        url = self.endpoint + "?" + urlencode({"tenant": tenant, "after": after})
        request = Request(url, headers={"Authorization": "Bearer " + self.token})
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            return json.load(response)


class Projection:
    def __init__(self, database):
        self.db = sqlite3.connect(database)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS claims(source, tenant, principal, epoch INTEGER, allowed INTEGER,
                PRIMARY KEY(source,tenant,principal));
            CREATE TABLE IF NOT EXISTS checkpoints(source, tenant, principal, epoch INTEGER, cursor INTEGER,
                PRIMARY KEY(source,tenant,principal,epoch));
            CREATE TABLE IF NOT EXISTS objects(source, tenant, principal, epoch INTEGER, id, version INTEGER, value,
                PRIMARY KEY(source,tenant,principal,epoch,id));
            CREATE TABLE IF NOT EXISTS seen_events(source, tenant, principal, epoch INTEGER, cursor INTEGER, content,
                PRIMARY KEY(source,tenant,principal,epoch,cursor));
        """)
        if "state" not in [c[1] for c in self.db.execute("PRAGMA table_info(objects)")]:
            with self.db:
                self.db.execute("ALTER TABLE objects ADD COLUMN state TEXT")
                self.db.execute("UPDATE objects SET state=CASE WHEN value IS NULL THEN 'deleted' ELSE 'active' END")

    def allow(self, source, tenant, principal, epoch, allowed):
        with self.db:
            self.db.execute("INSERT INTO claims VALUES(?,?,?,?,?) ON CONFLICT(source,tenant,principal) "
                            "DO UPDATE SET epoch=excluded.epoch, allowed=excluded.allowed "
                            "WHERE excluded.epoch>claims.epoch", (source, tenant, principal, epoch, int(allowed)))

    def authorized(self, binding):
        row = self.db.execute("SELECT epoch,allowed FROM claims WHERE source=? AND tenant=? AND principal=?",
                              binding[:3]).fetchone()
        if row != (binding[3], 1):
            raise PermissionError("CURRENT_AUTHORITY_REQUIRED")

    def snapshot(self, binding):
        with self.db:
            self.db.execute("BEGIN")
            self.authorized(binding)
            return dict(self.db.execute("SELECT id,value FROM objects WHERE source=? AND tenant=? AND principal=? "
                                        "AND epoch=? AND state='active' ORDER BY id", binding))

    def apply(self, binding, row):
        key=(*binding,row["id"])
        prior=self.db.execute("SELECT version,value,state FROM objects WHERE source=? AND tenant=? AND principal=? "
                              "AND epoch=? AND id=?",key).fetchone()
        old_version,old_value,old_state=prior or (0,None,"absent")
        version=row["version"]
        value=row["value"]
        state="deleted" if row["kind"]=="delete" else "active"
        if type(version) is not int or version<1:
            state,value,version="unknown",None,old_version
        elif old_state=="unknown" and (row["kind"]!="reconcile" or version<=old_version):
            state,value,version="unknown",None,max(version,old_version)
        elif version<old_version:
            return
        elif version==old_version:
            if state=="deleted" or old_state=="deleted":
                state,value="deleted",None
            elif old_state=="conflict" or old_value!=value:
                state,value="conflict",None
        if state!="active":
            value=None
        self.db.execute("INSERT OR REPLACE INTO objects VALUES(?,?,?,?,?,?,?,?)",(*key,version,value,state))

    def ingest(self, binding, adapter, observable=True, full=False, before_commit=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.authorized(binding)
            prior = self.db.execute("SELECT cursor FROM checkpoints WHERE source=? AND tenant=? AND principal=? "
                                    "AND epoch=?", binding).fetchone()
            after = prior[0] if prior and not full else 0
            rows = adapter.read(binding[1], after)
            cursor = after
            prior_events=dict(self.db.execute("SELECT cursor,content FROM seen_events WHERE source=? AND tenant=? "
                                              "AND principal=? AND epoch=?",binding)) if full else {}
            observed=set()
            for row in rows:
                if (row["tenant"] != binding[1] or type(row["cursor"]) is not int or row["cursor"] <= cursor
                        or row["kind"] not in ("upsert","delete","reconcile")
                        or row["kind"] != "delete" and row["value"] is None):
                    raise ValueError("INVALID_SOURCE_EVENT")
                cursor = row["cursor"]
                content=json.dumps(row,sort_keys=True,separators=(",",":"))
                observed.add(cursor)
                if cursor in prior_events:
                    if content!=prior_events[cursor]:
                        raise ValueError("CHANGED_SOURCE_HISTORY")
                    continue
                self.apply(binding,row)
                self.db.execute("INSERT INTO seen_events VALUES(?,?,?,?,?,?)",(*binding,cursor,content))
            if full and prior_events.keys()-observed:
                raise ValueError("INCOMPLETE_SOURCE_HISTORY")
            if before_commit:
                before_commit()
            self.db.execute("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?,?)", (*binding, cursor))
        return dict(descriptor={"source": binding[0], "tenant": binding[1], "principal": binding[2],
                                "policy_epoch": binding[3], "deletion_observable": observable},
                    snapshot_vector={binding[0]: cursor}, events=rows,
                    health="current" if observable else "unknown_deletions")
