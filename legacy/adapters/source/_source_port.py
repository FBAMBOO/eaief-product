"""An authenticated tenant session on an isolated source ledger. All operations recheck the source."""
from contextlib import closing
import json
import sqlite3


class Unavailable(Exception):
    """The source has no authority, version or evidence for the requested operation."""


OPERATIONS = ("describe","capabilities","probe","snapshot","discover","fetch","search",
              "change_feed","tombstones","verify_acl","health","revoke","close")


class SourceLedger:
    def __init__(self, path, *, authoritative_deletion_scope=None):
        self.path=path
        self.authoritative_deletion_scope=authoritative_deletion_scope
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS grants(tenant, principal, epoch INTEGER, scope, allowed INTEGER,
                    PRIMARY KEY(tenant,principal));
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, tenant, key, revision INTEGER, payload, op, acl,
                                    submitted_revision TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deletion_coverage(tenant TEXT, scope TEXT, through_sequence INTEGER NOT NULL,
                    PRIMARY KEY(tenant,scope));
            """)

    def grant(self, tenant, principal, epoch, scope, allowed):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO grants VALUES(?,?,?,?,?) ON CONFLICT(tenant,principal) DO UPDATE SET "
                       "epoch=excluded.epoch,scope=excluded.scope,allowed=excluded.allowed WHERE excluded.epoch>grants.epoch",
                       (tenant,principal,epoch,scope,allowed))

    def event(self, tenant, key, revision, payload, op="put", acl=("reader",)):
        # Numeric affinity would coerce JSON true, "1" and 1.0 to the integer 1.
        # Persist the source token separately; unsupported versions put the key in unknown.
        usable = revision if type(revision) is int and 0 < revision < 2**63 else None
        with closing(sqlite3.connect(self.path)) as db, db:
            cursor=db.execute("INSERT INTO events(tenant,key,revision,payload,op,acl,submitted_revision) VALUES(?,?,?,?,?,?,?)",
                       (tenant,key,usable,json.dumps(payload),op,json.dumps(acl),json.dumps(revision)))
            if self.authoritative_deletion_scope is not None:
                # This native writer owns the full stream. A missing or stale seal is never advanced over a gap.
                db.execute("UPDATE deletion_coverage SET through_sequence=? WHERE tenant=? AND scope=? "
                           "AND through_sequence=(SELECT coalesce(max(seq),0) FROM events WHERE tenant=? AND seq<?)",
                           (cursor.lastrowid,tenant,self.authoritative_deletion_scope,tenant,cursor.lastrowid))

    def declare_deletion_coverage(self, tenant, through_sequence):
        """Source owner publishes a reconciled watermark, or withdraws the declaration with None."""
        scope=self.authoritative_deletion_scope
        if not scope:
            raise Unavailable("Source does not own a complete deletion stream")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if through_sequence is None:
                db.execute("DELETE FROM deletion_coverage WHERE tenant=? AND scope=?",(tenant,scope))
                return
            head=db.execute("SELECT coalesce(max(seq),0) FROM events WHERE tenant=?",(tenant,)).fetchone()[0]
            if type(through_sequence) is not int or through_sequence!=head:
                raise Unavailable("Declaration requires the reconciled tenant watermark")
            db.execute("INSERT INTO deletion_coverage VALUES(?,?,?) ON CONFLICT(tenant,scope) "
                       "DO UPDATE SET through_sequence=excluded.through_sequence",(tenant,scope,head))


def deletion_coverage(db,tenant,scope,head):
    # Old ledgers carry no source declaration. Readers cannot migrate or grant coverage to themselves.
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='deletion_coverage'").fetchone():
        return False
    row=db.execute("SELECT through_sequence FROM deletion_coverage WHERE tenant=? AND scope=?",(tenant,scope)).fetchone()
    return row is not None and type(row[0]) is int and row[0]==head


class SourcePort:
    def __init__(self, path, tenant, principal, epoch, scope, project):
        self.path=path
        self.tenant=tenant
        self.principal=principal
        self.epoch=epoch
        self.scope=scope
        self.project=project
        self.closed=False

    def call(self, op, key=None, after=0, needle=""):
        if self.closed:
            raise Unavailable("closed")
        if op=="close":
            self.closed=True
            return "closed"
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True)) as db, db:
            db.row_factory=sqlite3.Row
            db.execute("BEGIN")
            grant=db.execute("SELECT epoch,scope,allowed FROM grants WHERE tenant=? AND principal=?",
                             (self.tenant,self.principal)).fetchone()
            if not grant or tuple(grant)!=(self.epoch,self.scope,1):
                raise Unavailable("source_delegation")
            if op not in OPERATIONS or op=="revoke":
                raise Unavailable("unsupported_on_read_only_port")
            head=db.execute("SELECT coalesce(max(seq),0) FROM events WHERE tenant=?",(self.tenant,)).fetchone()[0]
            complete=deletion_coverage(db,self.tenant,self.scope,head)
            if op in ("describe","capabilities","probe","health"):
                return {"source":self.scope,"tenant":self.tenant,"epoch":self.epoch,"mode":"read_only",
                        "deletion_status":"complete" if complete else "unknown_deletions",
                        "ops":[name for name in OPERATIONS if name!="revoke"],"revoke":"source_owner_only"}
            if not complete:
                raise Unavailable("unknown_deletions")
            rows=list(db.execute("SELECT * FROM events WHERE tenant=? ORDER BY seq",(self.tenant,)))
            latest={}
            for row in rows:
                object_id=row["key"]
                old=latest.get(object_id)
                acl=json.loads(row["acl"])
                record=dict(row, acl=set(acl) if isinstance(acl,list) else set())
                version=row["revision"]
                if type(version) is not int or version<1:
                    record.update(op="unknown", revision=old["revision"] if old else 0, acl=set())
                    latest[object_id]=record
                    continue
                if old and old["op"]=="unknown":
                    if row["op"]!="reconcile" or version<=old["revision"]:
                        old["revision"]=max(old["revision"],version)
                        continue
                if old is None or version>old["revision"]:
                    latest[object_id]=record
                elif version==old["revision"]:
                    old["acl"].intersection_update(record["acl"])
                    if "delete" in (old["op"],row["op"]):
                        old["op"]="delete"
                    elif old["payload"]!=row["payload"]:
                        old["op"]="conflict"
            def permitted(row):
                return self.principal in row["acl"] and row["op"] not in ("unknown","conflict")
            def project(row):
                if not row or not permitted(row) or row["op"]=="delete":
                    raise Unavailable("source_version_or_acl")
                payload=json.loads(row["payload"])
                payload["delegated_tenant"]=self.tenant
                payload["delegated_principal"]=self.principal
                payload["source_key"]=row["key"]
                payload["source_revision"]=row["revision"]
                return self.project(payload)
            if op in ("fetch","verify_acl"):
                val=project(latest.get(key))
                return val if op=="fetch" else True
            if op in ("discover","search","snapshot"):
                objects={}
                for object_id,row in latest.items():
                    try: val=project(row)
                    except Unavailable: continue
                    if op!="search" or needle.casefold() in json.dumps(val,ensure_ascii=False).casefold():
                        objects[object_id]=val
                return objects if op!="discover" else list(objects)
            # Do not expose the event history or identifier of a currently denied source row.
            changes=[]
            for row in rows:
                current=latest[row["key"]]
                reported_acl=json.loads(row["acl"])
                if (row["seq"]<=after or type(row["revision"]) is not int or row["revision"]<1 or not isinstance(reported_acl,list)
                        or self.principal not in reported_acl or not permitted(current)):
                    continue
                if op=="tombstones" and row["op"]!="delete":
                    continue
                if current["op"]=="delete" and row["revision"]>=current["revision"] and row["op"]!="delete":
                    continue
                if current["op"]!="delete":
                    try: project(current)
                    except Unavailable: continue
                changes.append({k:row[k] for k in ("seq","key","revision","op")})
            return changes
