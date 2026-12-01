"""Attach the reviewed CAP-04 chain to the original authenticated workspace resource operation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import prior_overlay
from context_service import DescriptiveService
from bindings import provision_policy

ACTOR,TENANT,SAMPLE=prior_overlay.ACTOR,prior_overlay.TENANT,prior_overlay.SAMPLE


def provisions(database,sample):
    prior_overlay.provisions(database,sample)
    with closing(sqlite3.connect(database)) as db,db:
        db.execute("""CREATE TABLE resource_oracles(tenant TEXT,actor TEXT,task TEXT,source_sha256 TEXT,
                   gold BLOB NOT NULL,PRIMARY KEY(tenant,actor,task,source_sha256)) STRICT""")
        with ZipFile(Path(__file__).parent) as archive:
            gold=archive.read("sample-gold.json")
        db.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",(TENANT,ACTOR,SAMPLE,sha256(sample).hexdigest(),gold))
        provision_policy(db,TENANT,ACTOR)


class QualifiedView:
    def __init__(self,prior,source,service,pool):
        self.prior,self.database,self.service,self.pool=prior,source.resolve(),service,pool
        self.descriptor=prior.descriptor

    def list(self,principal):
        return self.prior.list(principal)

    def execute(self,principal,operation,key,revision,params):
        resources=self.prior.resources
        if self.prior.delegate(principal) is not resources or operation!="impact" or params!={}:
            return self.prior.execute(principal,operation,key,revision,params)
        def fetch():
            summary=resources.execute(principal,operation,key,revision,params)["summary"]
            task,=[r for r in resources.tasks.list(principal) if r["id"]==key]
            with closing(sqlite3.connect(self.database.as_uri()+"?mode=ro",uri=True)) as db:
                identity=(principal["tenant"],principal["actor"],key)
                row=db.execute("SELECT body FROM current_sources WHERE tenant=? AND actor=? AND task=? AND enabled=1",identity).fetchone()
                if row is None:raise PermissionError("Resource was withdrawn")
                raw=row[0]
                if sha256(raw).hexdigest()!=summary["source_sha256"]:raise PermissionError("Resource changed during read")
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resource_oracles'").fetchone()
                gold=db.execute("SELECT gold FROM resource_oracles WHERE tenant=? AND actor=? AND task=? AND source_sha256=?",
                                (*identity,summary["source_sha256"])).fetchone() if exists else None
            return task,summary,raw,(gold[0] if gold else None)
        summary,chain=self.pool.submit(self.service.compare,principal,fetch,self.database).result()
        return {"summary":dict(summary,context_chain=chain)}


@contextmanager
def running(stack,env,space,actors,source,port,inputs,pg,home):
    with prior_overlay.running(stack,env,space,actors,source,port) as state, ThreadPoolExecutor(max_workers=1) as pool:
        resources=ExitStack()
        try:
            svc=DescriptiveService(inputs,pg,home/"resource-context",resources)
            space.views["U05"]=QualifiedView(space.views["U05"],source,svc,pool)
            yield state
        finally:
            pool.submit(resources.close).result()
