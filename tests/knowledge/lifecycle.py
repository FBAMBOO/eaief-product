"""Verify the M13 release reader against independent role, source, validation and approval records."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests/knowledge"),str(ROOT/"tests/sources")]
from authority_fixture import NativeKnowledge,SCOPE
from seal import seal


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    native=NativeKnowledge(out)
    roles={r:native.service(inputs,r) for r in ("author","verifier","business_approver","publisher","security","reader","dual")}
    checks=[]
    def check(case,want,got):
        entry=dict(case=case,expected=want,actual=got,passed=want==got)
        checks.append(entry)
        if not entry["passed"]:raise AssertionError(entry)
    def blocked(case,call):
        try:call()
        except (PermissionError,ValueError):check(case,True,True);return
        check(case,True,False)
    def issue(k,rev):
        doc,raw,val,app=native.content("tenant-A",k,rev)
        check(f"candidate {k}/{rev}",2,roles["author"].feedback(doc,raw))
        return doc,raw,val,app
    def advance(k,r,expected,state,role,proof=None,reason="scoped fixture operation"):
        return roles[role].transition(k,r,expected,state,proof_ref=proof,reason=reason)
    key="limits"
    doc,raw,val,app=issue(key,1)
    blocked("candidate cannot be read",lambda:roles["reader"].read(key,1,SCOPE))
    blocked("feedback cannot overwrite existing version",lambda:roles["author"].feedback(doc,raw))
    blocked("candidate bypass",lambda:advance(key,1,2,"active","publisher"))
    blocked("untyped version",lambda:advance(key,True,2,"verified","verifier",val))
    blocked("stale transition",lambda:advance(key,1,1,"verified","verifier",val))
    blocked("author cannot verify",lambda:advance(key,1,2,"verified","author",val))
    blocked("wrong issuer",lambda:advance(key,1,2,"verified","verifier",app))
    check("current independent validation",3,advance(key,1,2,"verified","verifier",val))
    doc2,raw2,val2,app2=issue(key,2)
    blocked("approval for different native version",lambda:advance(key,1,3,"accepted","business_approver",app2))
    blocked("typed proof ref",lambda:advance(key,1,3,"accepted","business_approver",app[:-1]+[True]))
    check("current independent business approval",4,advance(key,1,3,"accepted","business_approver",app))
    blocked("same principal under second publisher login",lambda:advance(key,1,4,"active","dual"))
    check("publish pointer",5,advance(key,1,4,"active","publisher"))
    check("actual source bytes",sha256(raw).hexdigest(),sha256(roles["reader"].read(key,1,SCOPE)).hexdigest())
    from jsonschema import Draft202012Validator,FormatChecker
    model=json.loads((inputs/"F11/contracts/eaief.v2.schema.json").read_bytes())
    def conform(name,obj):
        Draft202012Validator({"$ref":"#/$defs/"+name,"$defs":model["$defs"]},format_checker=FormatChecker()).validate(obj)
        check("frozen "+name,True,True)
    published=roles["reader"].current_record(key,1,SCOPE)
    conform("Knowledge",published)
    check("state versus content revision",[5,1],[published["revision"],published["content_revision"]])
    blocked("event awaits its independent authenticated relay",lambda:roles["security"].history_event(key,1,published["transition_ref"]))
    blocked("publisher cannot impersonate a relay",lambda:roles["publisher"].relay_transition(key,1,published["transition_ref"]))
    relay=native.service(inputs,"relay")
    delivered=relay.relay_transition(key,1,published["transition_ref"])
    check("separate role authenticated at durable relay",["tenant-A:M12","tenant-A:M13"],[delivered["producer_ref"],delivered["origin_producer_ref"]])
    check("repeated relay emits one stable envelope",delivered,relay.relay_transition(key,1,published["transition_ref"]))
    event=roles["security"].history_event(key,1,published["transition_ref"])
    conform("Event",event)
    check("reopened publication transition",["accepted","active",5],[event["data"]["old_state"],event["data"]["new_state"],event["sequence"]])
    blocked("no ordinary historical role",lambda:roles["reader"].history_event(key,1,published["transition_ref"]))
    blocked("cannot substitute a transition of another content revision",lambda:roles["security"].history_event(key,2,published["transition_ref"]))
    (out/"published-object.json").write_text(json.dumps({"Knowledge":published,"Event":event},indent=2),encoding="utf8")
    blocked("new subject no other tenant use",lambda:native.service(inputs,"reader","tenant-B").read(key,1,SCOPE))
    blocked("different purpose",lambda:roles["reader"].read(key,1,("local-domain","SIM","training")))
    blocked("attestation expired at exact boundary",lambda:native.service(inputs,"reader",clock=lambda:24).read(key,1,SCOPE))
    advancing=iter((23,24))
    blocked("attestation expires in decision",lambda:native.service(inputs,"reader",clock=lambda:next(advancing)).read(key,1,SCOPE))
    with closing(sqlite3.connect(native.auth)) as d,d:
        d.execute("UPDATE source_objects SET live=0 WHERE kind='evidence' AND revision=1 AND tenant='tenant-A'")
    blocked("withdrawing native evidence after publication",lambda:roles["reader"].read(key,1,SCOPE))
    with closing(sqlite3.connect(native.auth)) as d,d:
        d.execute("UPDATE source_objects SET live=1 WHERE kind='evidence' AND revision=1 AND tenant='tenant-A'")
        old=d.execute("SELECT signature FROM attestations WHERE tenant='tenant-A' AND kind='approval' AND revision=1").fetchone()[0]
        d.execute("UPDATE attestations SET signature=? WHERE tenant='tenant-A' AND kind='approval' AND revision=1",(bytes(64),))
    blocked("same issued identity with changed signature",lambda:roles["reader"].read(key,1,SCOPE))
    with closing(sqlite3.connect(native.auth)) as d,d:
        d.execute("UPDATE attestations SET signature=? WHERE tenant='tenant-A' AND kind='approval' AND revision=1",(old,))
    check("restored original provenance",raw.decode(),roles["reader"].read(key,1,SCOPE).decode())
    check("second version independent verification",3,advance(key,2,2,"verified","verifier",val2))
    check("second version independent approval",4,advance(key,2,3,"accepted","business_approver",app2))
    barrier=Barrier(2)
    def publish(_):
        barrier.wait(timeout=5)
        try:advance(key,2,4,"active","publisher");return "published"
        except (ValueError,PermissionError):return "denied"
    with ThreadPoolExecutor(max_workers=2) as pool:
        check("concurrent CAS publication",["denied","published"],sorted(pool.map(publish,range(2))))
    blocked("superseded old revision",lambda:roles["reader"].read(key,1,SCOPE))
    check("successor after reopen",raw2.decode(),native.service(inputs,"reader").read(key,2,SCOPE).decode())
    for k,dest,actor in (("suspect","quarantined","security"),("discard","rejected","verifier")):
        doc3,_,_,_=issue(k,1)
        blocked(k+" reason required",lambda:advance(k,1,2,dest,actor,reason=" "))
        check(k+" retained outcome",3,advance(k,1,2,dest,actor))
        blocked(k+" never visible",lambda:roles["reader"].read(k,1,SCOPE))
    check("source tombstone",6,advance(key,2,5,"revoked","security"))
    blocked("revoked is terminal",lambda:advance(key,2,6,"active","publisher"))
    blocked("revocation survives fresh endpoint",lambda:native.service(inputs,"reader").read(key,2,SCOPE))
    blocked("latest contract cannot expose superseded item",lambda:roles["reader"].current_record(key,1,SCOPE))
    check("scoped custody can see prior publication after withdrawal",event,
          native.service(inputs,"custodian").history_event(key,1,published["transition_ref"]))
    blocked("cannot replace same tombstoned candidate",lambda:roles["author"].feedback(doc2,raw2))
    with closing(sqlite3.connect(native.state.as_uri()+"?mode=ro",uri=True)) as observer:
        records=observer.execute("SELECT tenant,knowledge_id,revision,state_revision,state,actor,reason FROM history ORDER BY tenant,knowledge_id,revision,state_revision").fetchall()
        check("immutable successor predecessor",["raw","candidate","verified","accepted","active","superseded"],
              [r[4] for r in records if r[1:3]==(key,1)])
        check("complete validated and approved provenance",["raw","candidate","verified","accepted","active","revoked"],
              [r[4] for r in records if r[1:3]==(key,2)])
    from upstream import run as upstream_run
    upstream_run(inputs,pg,out/"upstream")
    checks.extend(json.loads(line) for line in (out/"upstream/checks.jsonl").read_text(encoding="utf8").splitlines())
    (out/"observer.json").write_text(json.dumps(records,indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(r)+"\n" for r in checks),encoding="utf8")
    seal(ROOT,"W10-T01",out,["src/eaief/knowledge/__init__.py","src/eaief/knowledge/authority.sql","tests/knowledge/authority_fixture.py",
         "tests/knowledge/lifecycle.py","tests/knowledge/upstream.py"],"Local M13 state, independently delegated source bytes and M09/M10 signed attestations. "
         "Separation of principals, content/state versions, effective scope, historical read restrictions and source/tenant-qualified publication.",
         "service/python -I -B tests/knowledge/lifecycle.py <verified inputs> <local PostgreSQL bin> <new output>")


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
