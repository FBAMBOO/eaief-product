"""Read a claim and its versioned origins through the caller's scoped storage port."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import rfc8785
from .trace_policy import check_analytical_policy

KINDS=frozenset({"source","policy","tool"})
UNOBSERVED={"state":"unknown"}

class SQLiteTraceStore:
    """Open a provisioned trace archive using the caller's scoped, expiring read token."""

    def __init__(self,database,token):
        self.uri=Path(database).resolve().as_uri()+"?mode=ro"
        self.token_sha256=sha256(token.encode()).hexdigest()

    @contextmanager
    def snapshot(self):
        with closing(sqlite3.connect(self.uri,uri=True)) as db:
            db.execute("BEGIN")
            yield _BoundTrace(db,self.token_sha256)


class _BoundTrace:
    def __init__(self,db,token):
        self.db=db
        self.token=token

    def read_claim(self,task,claim_id):
        row=self.db.execute("""SELECT c.tenant,c.body FROM claim c JOIN claim_grant g
            USING(tenant,task,id) WHERE g.token_sha256=? AND g.expires>unixepoch()
            AND c.task=? AND c.id=?""",(self.token,task,claim_id)).fetchall()
        if len(row)!=1:return None
        tenant,raw=row[0]
        claim=json.loads(raw)
        if not isinstance(claim,dict) or claim.get("tenant")!=tenant:
            raise ValueError("Trace identity differs from its authorized tenant")
        check_analytical_policy(self.db,tenant,task,claim_id,claim)
        return claim

    def read_version(self,tenant,kind,key,revision):
        row=self.db.execute("""SELECT o.producer,o.body FROM origin o JOIN origin_grant g
            USING(tenant,kind,id,revision) WHERE g.token_sha256=? AND g.expires>unixepoch()
            AND o.tenant=? AND o.kind=? AND o.id=? AND o.revision=?""",
            (self.token,tenant,kind,key,revision)).fetchone()
        return dict(producer=row[0],body=json.loads(row[1])) if row else None


class ClaimTraceReader:
    """The store authenticates the current reader on every claim and version read.

    Both reads return None when absent or inaccessible. read_version returns the
    producer-qualified immutable body from the source, independently of the claim.
    """

    def __init__(self, store):
        self.store=store

    def read(self,task,claim_id):
        with self.store.snapshot() as view:
            return self._read(view,task,claim_id)

    def _read(self,view,task,claim_id):
        claim=view.read_claim(task,claim_id)
        if claim is None:
            return dict(UNOBSERVED)
        if (not isinstance(claim,dict) or claim.get("task")!=task or claim.get("id")!=claim_id
                or not isinstance(claim.get("tenant"),str) or not claim["tenant"]):
            raise ValueError("Trace identity mismatch")
        refs=claim.get("evidence")
        if not isinstance(refs,list) or not refs or not all(isinstance(r,dict) for r in refs):
            raise ValueError("Missing trace evidence")
        if not KINDS.issubset({r.get("kind") for r in refs}):
            raise ValueError("Missing a mandatory trace origin")
        origins=[]
        seen=set()
        for ref in refs:
            kind=ref.get("kind")
            revision=ref.get("revision")
            if (ref.get("tenant")!=claim["tenant"] or not isinstance(kind,str) or not kind
                    or not isinstance(ref.get("id"),str) or not ref["id"]
                    or type(revision) is not int or revision<1
                    or not isinstance(ref.get("producer"),str) or not ref["producer"]):
                raise ValueError("Unbound trace origin")
            key=(claim["tenant"],kind,ref["id"],revision)
            if key in seen:
                raise ValueError("Duplicate trace origin")
            seen.add(key)
            current=view.read_version(*key)
            if current is None:
                return dict(UNOBSERVED)
            if (current.get("producer")!=ref["producer"] or "body" not in current
                    or sha256(rfc8785.dumps(current["body"])).hexdigest()!=ref.get("sha256")):
                raise ValueError("Trace origin differs from its immutable version")
            origins.append({k:ref[k] for k in ("tenant","kind","id","revision","producer","sha256")})
        # Recheck grant and head after the version reads before exposing metadata.
        if view.read_claim(task,claim_id)!=claim:
            return dict(UNOBSERVED)
        return dict(state="verified",task=task,id=claim_id,origins=origins,
                    internal_model_tokens=None,internal_model_messages=None)
