"""Reconcile an authorized catalog session against an independently writable native IAM source."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/sources")]
from scoped_fixture import scoped_fixture
from adapters.source.class_11 import open_source,encode
from adapters.source.scoped import Unavailable


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    native=out/"iam.sqlite"
    node="W04-S11"
    acl=["analyst","local-reader"]
    acl_digest=sha256(encode(acl)).hexdigest()
    role={"resource":"record-A","delegation":"read-one","policy_epoch":5,"acl_sha256":acl_digest}
    tenant="site_east"
    entry={"epoch":5,"decision":"allow","acl":acl}
    head=dict(tenant=tenant,actor="analyst",delegation="read-one",enabled=True,epoch=5,revision=1,
              expires=int(time())+1800,acl_sha256=acl_digest,decision_sha256=sha256(encode(entry)).hexdigest())
    def sql(query,args=()):
        with closing(sqlite3.connect(native)) as db,db:
            db.execute(query,args)
    sql("CREATE TABLE authority_version(tenant,resource,revision INTEGER,body BLOB,PRIMARY KEY(tenant,resource,revision))")
    sql("CREATE TABLE active_delegation(tenant,actor,resource,body BLOB,PRIMARY KEY(tenant,actor,resource))")
    for owner in (tenant,"site_west"):
        sql("INSERT INTO authority_version VALUES(?,?,?,?)",(owner,"record-A",1,encode(entry)))
        sql("INSERT INTO active_delegation VALUES(?,?,?,?)",(owner,"analyst","record-A",encode(dict(head,tenant=owner))))
    checks=[]
    def check(name,actual,expected):
        checks.append({"case":name,"actual":actual,"expected":expected,"passed":actual==expected})
        if actual!=expected:raise AssertionError(checks[-1])
    def deny(name,fn):
        try:fn()
        except Unavailable:check(name,"denied","denied")
        else:check(name,"accepted","denied")
    with scoped_fixture(inputs,pg,out,"S11",policy=role) as (cat,ledger,set_grant,_,observer):
        port=open_source(cat,out)
        def at_head(value):
            sql("UPDATE active_delegation SET body=? WHERE tenant=?",(encode(value),tenant))
        def at_record(value):
            sql("UPDATE authority_version SET body=? WHERE tenant=? AND revision=1",(encode(value),tenant))
        payload={"source_policy":{"resource":"foreign"},"decision":"allow","epoch":77}
        ledger.event(tenant,"record-A",1,payload,acl=["analyst"])
        ledger.event(tenant,"private",1,payload,acl=["another"])
        ledger.event("site_west","record-A",1,payload,acl=["analyst"])
        expected=dict(principal="analyst",tenant=tenant,resource="record-A",delegation="read-one",epoch=5,policy_sha256=acl_digest)
        fetch=lambda:port.call("read","record-A")
        check("delegation/principal/current native ACL",fetch(),expected)
        for op in ("describe","capabilities","probe","health"):
            check("normal "+op,port.call(op)["source"],"S11")
        check("only current readable key",port.call("discover"),["record-A"])
        check("current snapshot",port.call("snapshot"),{"record-A":expected})
        check("authorized search",port.call("search",needle="read-one"),{"record-A":expected})
        check("independent native identity",port.call("verify_acl","record-A"),True)
        check("authorized stream",[(r["key"],r["revision"]) for r in port.call("changes")],[("record-A",1)])
        deny("no administration",lambda:port.call("revoke"))
        deny("no foreign grant",lambda:port.call("read","private"))
        for case,delta in (("revoked",{"enabled":False}),("superseded",{"revision":2}),("old epoch",{"epoch":4}),
                           ("bool epoch",{"epoch":True}),("typed revision",{"revision":True}),("expired",{"expires":0}),
                           ("wrong tenant",{"tenant":"site_west"}),("one other actor",{"actor":"local-reader"}),
                           ("other delegation",{"delegation":"all"}),("bad native ACL digest",{"acl_sha256":"0"*64}),
                           ("wrong native evidence pin",{"decision_sha256":"a"*64})):
            at_head({**head,**delta})
            deny(case,fetch)
        at_head(head)
        for case,delta in (("native deny",{"decision":"deny"}),("unknown",{"decision":"unknown"}),
                           ("forged ACL",{"acl":["other"]}),("non-integer epoch",{"epoch":"5"})):
            modified={**entry,**delta}
            at_record(modified)
            at_head(dict(head,decision_sha256=sha256(encode(modified)).hexdigest()))
            deny(case,fetch)
        at_record(entry)
        at_head(head)
        real=port.projector
        def withdraw(root,row):
            result=real(root,row)
            at_head(dict(head,enabled=False))
            return result
        port.projector=withdraw
        deny("native revocation between source read and delivery",fetch)
        port.projector=real
        deny("native revoked persists",fetch)
        at_head(head)
        check("native reinstated",fetch(),expected)
        for idx,delta in enumerate(({"acl_sha256":"5"*64},{"policy_epoch":True},{"delegation":"other"},{"resource":"else"}),2):
            set_grant(idx,policy={**role,**delta})
            deny("catalog bound field "+str(idx),fetch)
        set_grant(6,False)
        for op in ("read","describe","capabilities","probe","health","discover","search","snapshot","verify_acl","changes","tombstones"):
            deny("current PG withdrawal "+op,lambda op=op:port.call(op,"record-A"))
        set_grant(7)
        check("fresh dual authority",fetch(),expected)
        ledger.event(tenant,"record-A",2,{},"delete",acl=["analyst"])
        check("observed tombstone",[(r["key"],r["revision"]) for r in port.call("tombstones")],[("record-A",2)])
        deny("hard obligation after deletion",fetch)
        check("close",port.call("close"),"closed")
        deny("closed",fetch)
        epochs=observer.execute("SELECT revision,authorized FROM eaief_catalog.source_evidence WHERE tenant=%s ORDER BY revision",(tenant,)).fetchall()
        check("independent PG withdrawal, authorized epochs",epochs,[(n,n!=6) for n in range(1,8)])
    (out/"checks.jsonl").write_bytes(b"".join(encode(c)+b"\n" for c in checks))
    pin=lambda p:sha256(p.read_bytes()).hexdigest()
    d=ROOT/"evidence/admission/project-development/dispatch"
    current=json.loads((d/"current.json").read_bytes())
    reg=json.loads((d/current["registry"]["path"]).read_bytes())["records"]
    original=reg.get(node,{})
    if node not in json.loads((d/current["dispatch"]["path"]).read_bytes())["ready_product_cards"] and original.get("status")!="ACCEPTED":
        raise ValueError("Card not eligible")
    card=next(r for r in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if r["id"]==node)
    names=["adapters/source/class_11/__init__.py","adapters/source/scoped.py","adapters/source/_source_port.py",
           "tests/sources/identity_source.py","tests/sources/scoped_fixture.py","tests/catalog/source_fixture.py"]
    manifest=dict(node_id=node,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),
                  components={k:pin(ROOT/k) for k in names},upstream_subjects={k:reg[k]["subject_sha256"] for k in card["deps"]},
                  inputs={n:pin(inputs/n) for n in card["detail"]["inputs"]},assertions=len(checks),
                  evidence={p.name:pin(p) for p in sorted(out.iterdir()) if p.is_file()},
                  replay="service/python -I -B tests/sources/identity_source.py .runtime/verified <pg bin> <fresh-dir>",
                  scope="Current local IAM principal delegation and epoch, native source ACL + policy digest, PG M03 and rechecked SQLite state.",
                  limits="Local authorities and trusted literal synthetic records. Corporate IdP, SSO, connection and physical policy owner await qualification.")
    if original.get("status")=="ACCEPTED":
        manifest.update(purpose="read_only_replay",accepted_subject_sha256=original["subject_sha256"])
    (out/"manifest.json").write_bytes(encode(manifest))
    print(node,len(checks),pin(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
