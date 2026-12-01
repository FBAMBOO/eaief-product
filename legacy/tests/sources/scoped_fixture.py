"""Provision source-class tests with independent local M02, M03 and native feed authorities."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/catalog")]
from eaief.catalog import Catalog
from source_fixture import claim,provision,publish


@contextmanager
def scoped_fixture(inputs,pg,out,class_id,*,policy=None,complete_deletions=True):
    from adapters.source.scoped import SourceLedger
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with provision(ROOT,inputs,pg,out,mappings={"permit":"adapter"}) as (clients,admin,observer,_):
        reg,store,refs=clients["site_east"]
        catalog=Catalog(store,reg,refs["file"])
        ledger=SourceLedger(out/"native-ledger.sqlite",authoritative_deletion_scope=class_id if complete_deletions else None)
        if complete_deletions:
            ledger.declare_deletion_coverage("site_east",0)
        def set_grant(epoch,allow=True,*,policy=policy):
            source=dict(actor="analyst",epoch=epoch,class_id=class_id,scope=class_id,ledger=ledger.path.name,policy=policy or {})
            row=claim(source,epoch,epoch,end=2**53-1,field="permit")
            del row["known_until"]
            publish(admin,"site_east","file","@adapter/analyst",row,authorized=allow)
            catalog.capture("@adapter/analyst",epoch)
            ledger.grant("site_east","analyst",epoch,class_id,allow)
        set_grant(1)
        yield catalog,ledger,set_grant,admin,observer
