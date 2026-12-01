"""Provision a temporary, non-enterprise SIM authority for integration and independent checks."""
from hashlib import sha256
import json
import time

from eaief.registry import initialize


def session(db, token, tenant, actor, role):
    db.execute("INSERT INTO session_binding VALUES (?,?,?,?,?,?)",
               (sha256(token.encode()).hexdigest(),tenant,actor,role,"SIM",int(time.time())+7200))


def allow(db, tenant, actor, operation, resource):
    db.execute("INSERT OR IGNORE INTO resource_grant VALUES (?,?,?,?,?)",(tenant,actor,operation,resource,int(time.time())+7200))


def reference(db, tenant, kind, object_id, revision, actors, **attributes):
    ref = dict(tenant=tenant,kind=kind,id=object_id,revision=revision)
    key = (tenant,kind,object_id,revision)
    db.execute("INSERT OR IGNORE INTO ref_record(tenant,kind,id,revision,body) VALUES (?,?,?,?,?)",
               (*key,json.dumps({**ref,**attributes}).encode()))
    for actor in actors:
        db.execute("INSERT OR IGNORE INTO ref_reader VALUES (?,?,?,?,?,?)",(tenant,actor,kind,object_id,revision,int(time.time())+7200))
    return ref
