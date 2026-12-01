"""Check source-declared deletion completeness through each normal reference adapter."""
from contextlib import closing
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/sources"),str(ROOT/"integrations/20261130/system-integration")]
from adapters.source._source_port import SourceLedger,Unavailable
from scoped_fixture import scoped_fixture
from source_ports import run as positive


def run(kind,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    positive(kind,inputs,pg,out/"complete-source")
    checks=[]

    def expect(name,got,want):
        checks.append(dict(case=name,actual=got,expected=want))
        assert got==want,checks[-1]

    def attempt(fn):
        try:
            return fn()
        except Unavailable as exc:
            return str(exc)

    with TemporaryDirectory() as scratch:
        root=Path(scratch)
        if kind=="S11":
            with closing(sqlite3.connect(root/"iam.sqlite")) as db:
                db.executescript("CREATE TABLE authority_version(tenant,resource,revision,body BLOB);"
                                 "CREATE TABLE active_delegation(tenant,actor,resource,body BLOB)")
        with scoped_fixture(inputs,pg,root,kind,complete_deletions=False) as (catalog,ledger,grant,admin,observer):
            source=import_module("adapters.source.class_"+str(int(kind[1:]))).open_source(catalog,root)
            tenant="site_east"
            def unknown(label):
                expect(label+"/health",source.call("health")["deletion_status"],"unknown_deletions")
                for op in ("fetch","snapshot","discover","changes","tombstones","search","verify_acl"):
                    expect(label+"/"+op,attempt(lambda:source.call(op,"obj")),"unknown_deletions")

            ledger.event(tenant,"obj",1,{},acl=["analyst"])
            unknown("source does not assert coverage")
            owner=SourceLedger(ledger.path,authoritative_deletion_scope=kind)
            owner.declare_deletion_coverage("site_west",0)
            other=SourceLedger(ledger.path,authoritative_deletion_scope="OTHER")
            other.declare_deletion_coverage(tenant,1)
            unknown("other source scope and tenant declarations")
            expect("cannot confirm a future watermark",attempt(lambda:owner.declare_deletion_coverage(tenant,2)),
                   "Declaration requires the reconciled tenant watermark")
            owner.declare_deletion_coverage(tenant,1)
            expect("exact authority read through watermark 1",source.call("health")["deletion_status"],"complete")
            ledger.event(tenant,"obj",2,{},"delete",acl=["analyst"])
            unknown("native feed advances without coverage")
            owner.event(tenant,"obj",3,{},"delete",acl=["analyst"])
            unknown("ordinary events cannot heal missing coverage")
            owner.declare_deletion_coverage(tenant,3)
            expect("source reconciles through watermark 3",source.call("health")["deletion_status"],"complete")
            expect("native tombstones after reconciliation",[r["revision"] for r in source.call("tombstones")],[2,3])
            owner.declare_deletion_coverage(tenant,None)
            grant(2)
            unknown("grant refresh does not restore withdrawn source declaration")
            # Represent a pre-upgrade physical ledger containing only events and grants.
            with closing(sqlite3.connect(ledger.path)) as db,db:
                db.execute("DROP TABLE deletion_coverage")
            unknown("legacy physical ledger")
            original=SourceLedger(ledger.path,authoritative_deletion_scope=kind)
            unknown("upgraded physical ledger remains unknown")
            original.declare_deletion_coverage(tenant,3)
            expect("explicit owner reconciliation restores old physical ledger",source.call("health")["deletion_status"],"complete")
            native=observer.execute("SELECT tenant,source_key,entity_id,revision,authorized FROM eaief_catalog.source_evidence ORDER BY 1,2,3,4").fetchall()
            pg_id=admin.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
            with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
                coverage=db.execute("SELECT tenant,scope,through_sequence FROM deletion_coverage").fetchall()
                events=db.execute("SELECT seq,tenant,key,revision,op FROM events ORDER BY seq").fetchall()
    receipt=dict(kind=kind,checks=checks,source_authority=native,coverage=coverage,events=events,cluster=str(pg_id),
                components={str(p.relative_to(ROOT).as_posix()):sha256(p.read_bytes()).hexdigest()
                            for p in (ROOT/"adapters/source/_source_port.py",ROOT/"adapters/source/scoped.py")})
    (out/"checks.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    print(kind,len(checks))


if __name__=="__main__":
    run(sys.argv[1],*(Path(arg).resolve() for arg in sys.argv[2:]))
