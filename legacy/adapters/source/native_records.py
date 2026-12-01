"""Open an independently authorized native record and verify the stored original bytes."""
from contextlib import closing,contextmanager
from hashlib import sha256
import json
import sqlite3
from .scoped import ScopedSource,Unavailable,resource


def require(condition,reason):
    if not condition:
        raise Unavailable(reason)


@contextmanager
def read_db(root,relative):
    with closing(sqlite3.connect(resource(root,relative).as_uri()+"?mode=ro",uri=True,timeout=2)) as db,db:
        db.execute("BEGIN")
        yield db


def native(root,event):
    policy=event["source_policy"]
    require(isinstance(policy,dict) and isinstance(policy.get("record_store"),str),"source policy")
    args=(event["delegated_tenant"],event["source_key"],event["source_revision"],event["delegated_principal"])
    with read_db(root,policy["record_store"]) as db:
        row=db.execute("SELECT body FROM native_record WHERE tenant=? AND object_id=? AND revision=? AND principal=?",args).fetchall()
    require(len(row)==1 and isinstance(row[0][0],bytes),"native version or independent principal")
    raw=row[0][0]
    require(0<len(raw)<=1048576 and sha256(raw).hexdigest()==event.get("native_sha256"),"native bytes changed")
    try:
        record=json.loads(raw)
    except (UnicodeError,ValueError) as exc:
        raise Unavailable("invalid native JSON") from exc
    require(isinstance(record,dict),"expected a native object")
    return record,policy


def port(catalog,native_root,kind,parser):
    def project(root,event):
        try:
            record,policy=native(root,event)
            return parser(root,event,record,policy)
        except (KeyError,TypeError,IndexError,sqlite3.Error,OSError,UnicodeError,ValueError) as exc:
            raise Unavailable("Unavailable source fields or native resource") from exc
    return ScopedSource(catalog,native_root,kind,project)
