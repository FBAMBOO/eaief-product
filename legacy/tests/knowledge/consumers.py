"""Observe eight independently persisted consumer projections across 30 withdrawals and 64 reuse tasks."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import statistics
import sys
from time import monotonic_ns

import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/knowledge"),str(ROOT/"tests/sources")]
from authority_fixture import NativeKnowledge,SCOPE
from seal import seal


def run(inputs,out):
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    out.mkdir(parents=True,exist_ok=False)
    authority=NativeKnowledge(out)
    consumers={f"consumer-{i}":out/f"consumer-{i}.sqlite" for i in range(8)}
    for name,path in consumers.items():initialize_projection(name,path)
    with closing(sqlite3.connect(authority.auth)) as db,db:
        db.executescript((ROOT/"src/eaief/knowledge/invalidation/retention.sql").read_text(encoding="utf8"))
    checks=[]
    measurements=[]
    def check(name,want,actual):
        checks.append(dict(case=name,expected=want,actual=actual,passed=want==actual))
        if want!=actual:raise AssertionError(checks[-1])
    def denied(name,operation):
        try:operation()
        except (PermissionError,ValueError):check(name,True,True)
        else:check(name,True,False)
    def port(role,tenant="tenant-A"):
        return KnowledgeConsumers(authority.service(inputs,role,tenant),consumers)
    def release(tenant,key,rev,epoch):
        doc,raw,validation,approval=authority.content(tenant,key,rev,epoch=epoch)
        authority.service(inputs,"author",tenant).feedback(doc,raw)
        for i,(role,dest,proof) in enumerate((("verifier","verified",validation),("business_approver","accepted",approval),
                                               ("publisher","active",None)),2):
            authority.service(inputs,role,tenant).transition(key,rev,i,dest,proof_ref=proof)
        return raw
    worker=port("security")
    reader=port("reader")
    custody=port("custodian")
    foreign=port("reader","tenant-B")
    for trial in range(30):
        key=f"register-{trial}"
        raw=release("tenant-A",key,1,trial+1)
        other=release("tenant-B",key,1,1)
        for name in consumers:
            reader.cache(name,key,1,SCOPE)
            foreign.cache(name,key,1,SCOPE)
        held=trial%2==0
        if held:
            with closing(sqlite3.connect(authority.auth)) as db,db:
                for operation in ("hold","inspect","release"):
                    db.execute("INSERT INTO retention_order VALUES(?,?,?,?,?,?,?,?,?,1)",
                               ("tenant-A",key,1,rfc8785.dumps(SCOPE),"custodian",operation,f"SIM/{key}/{operation}",1,25))
            denied(f"{trial}/missing specific hold order",lambda:custody.hold(key,1,SCOPE,order_ref="wrong",reason="SIM"))
            custody.hold(key,1,SCOPE,order_ref=f"SIM/{key}/hold",reason="SIM retention order")
        source=consumers["consumer-0"]
        backup=out/f"prior-copy-{trial}.sqlite"
        with closing(sqlite3.connect(source)) as live,closing(sqlite3.connect(backup)) as before:
            live.backup(before)
        other_scope=rfc8785.dumps(("another-domain","SIM","custody"))
        mark=f"other-purpose/{trial}"
        with closing(sqlite3.connect(source)) as live,live:
            live.execute("INSERT INTO projection VALUES(?,?,?,?,?)",("tenant-A",mark,1,other_scope,b"outside reader's restore scope"))
        before_commit=monotonic_ns()
        authority.service(inputs,"security").transition(key,1,5,"revoked",reason="source withdrawal")
        after_commit=monotonic_ns()
        visibility={}
        for name in consumers:
            denied(f"{trial}/{name}/immediate",lambda:reader.read(name,key,1,SCOPE))
            visibility[name]=monotonic_ns()
        # An unavailable target must leave an explicit pending receipt without disturbing other consumers.
        unavailable=consumers["consumer-7"].with_suffix(".offline")
        consumers["consumer-7"].rename(unavailable)
        try:
            first=worker.invalidate(key,1)
            check(f"{trial}/pending",["consumer-7"],[name for name,r in first.items() if r["status"]=="pending"])
        finally:
            unavailable.rename(consumers["consumer-7"])
        done=worker.invalidate(key,1)
        check(f"{trial}/eight acknowledgements",8,sum(r["status"]=="cleared" for r in done.values()))
        for name,path in consumers.items():
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                rows=db.execute("SELECT tenant,body FROM projection WHERE knowledge_id=? AND revision=1",(key,)).fetchall()
            check(f"{trial}/{name}/only foreign bytes retained",[("tenant-B",sha256(other).hexdigest())],
                  [(t,sha256(body).hexdigest()) for t,body in rows])
            received=int(done[name]["observed_monotonic_ns"])
            check(f"{trial}/{name}/native commit follows authoritative denial",True,
                  before_commit<=after_commit<=visibility[name]<=received<=monotonic_ns())
            measurements.append(dict(round=trial,consumer=name,elapsed_seconds=(received-before_commit)/1e9,
                 lower_seconds=(received-after_commit)/1e9,tombstone_commit_bracket_ns=[before_commit,after_commit],
                 new_use_denied_monotonic_ns=visibility[name],receipt=done[name]))
        check(f"{trial}/unchanged receipt set",done,worker.invalidate(key,1))
        # A late acknowledgement from an earlier successful cycle cannot suppress a newly observed stale copy.
        with closing(sqlite3.connect(source)) as live,live:
            live.execute("INSERT INTO projection VALUES(?,?,?,?,?)",("tenant-A",key,1,rfc8785.dumps(SCOPE),raw))
        repaired=worker.invalidate(key,1)
        check(f"{trial}/old clear receipt cannot conceal newly restored native row",True,
              int(repaired["consumer-0"]["observed_monotonic_ns"])>int(done["consumer-0"]["observed_monotonic_ns"]) and
              repaired["consumer-0"]["rows_removed"]==1)
        reader.restore("consumer-0",backup)
        denied(f"{trial}/reject live file as its own backup",lambda:reader.restore("consumer-0",source))
        with closing(sqlite3.connect(source)) as obs:
            check(f"{trial}/same-tenant projection outside purpose retained",b"outside reader's restore scope",
                  obs.execute("SELECT body FROM projection WHERE tenant='tenant-A' AND knowledge_id=?",(mark,)).fetchone()[0])
        denied(f"{trial}/restored old copy",lambda:reader.read("consumer-0",key,1,SCOPE))
        check(f"{trial}/other tenant readable",other,foreign.read("consumer-0",key,1,SCOPE))
        if held:
            order=f"SIM/{key}/inspect"
            denied(f"{trial}/reader cannot open retained original",lambda:reader.inspect_hold(key,1,SCOPE,order_ref=order))
            check(f"{trial}/custody original",raw,custody.inspect_hold(key,1,SCOPE,order_ref=order))
            custody.release_hold(key,1,SCOPE,order_ref=f"SIM/{key}/release",reason="SIM retention period ended")
            denied(f"{trial}/released hold",lambda:custody.inspect_hold(key,1,SCOPE,order_ref=order))
        with closing(sqlite3.connect(authority.state)) as db:
            check(f"{trial}/normal released-body purged",None,db.execute("SELECT body FROM documents WHERE tenant='tenant-A' AND knowledge_id=? AND revision=1",(key,)).fetchone()[0])
    # Interleave same-name correct active knowledge and a conflicting, later unverified proposal.
    reuse=[]
    for i in range(64):
        key=f"reuse-{i}";raw=release("tenant-A",key,1,31)
        doc,proposal,_,_=authority.content("tenant-A",key,2,text=f"unverified proposal {i}",epoch=31)
        authority.service(inputs,"author").feedback(doc,proposal)
        name=f"consumer-{i%8}"
        reader.cache(name,key,1,SCOPE)
        direct=authority.service(inputs,"reader").read(key,1,SCOPE)
        cached=reader.read(name,key,1,SCOPE)
        check(f"{key}/direct and active reuse",raw,direct)
        check(f"{key}/cache-source agreement",direct,cached)
        denied(f"{key}/unverified candidate",lambda:reader.cache(name,key,2,SCOPE))
        reuse.append(dict(task=i,active_sha256=sha256(cached).hexdigest(),source_sha256=sha256(direct).hexdigest(),
                          rejected_newer_proposal=sha256(proposal).hexdigest()))
    p95=statistics.quantiles([r["elapsed_seconds"] for r in measurements],n=100,method="inclusive")[94]
    check("30 x 8 native consumer receipts",240,len(measurements))
    check("bounded local P95 at most 60 seconds",True,p95<=60)
    for k in checks:
        for field in ("expected","actual"):
            if isinstance(k[field],bytes):
                k[field]=sha256(k[field]).hexdigest()
    for name,rows in (("checks",checks),("measurements",measurements),("reuse",reuse)):
        (out/(name+".jsonl")).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
    seal(ROOT,"W10-T02",out,["src/eaief/knowledge/invalidation/__init__.py","src/eaief/knowledge/__init__.py",
          "src/eaief/knowledge/authority.sql","src/eaief/knowledge/invalidation/retention.sql",
          "tests/knowledge/authority_fixture.py","tests/knowledge/consumers.py"],
         "Isolated eight-file consumer system, distinct source authority, durable native receipts and retention. "
         "Physical source removal, organization retention rules and organization SLA require separate qualification.",
         "service/python -I -B tests/knowledge/consumers.py <verified inputs> <fresh output>")


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
