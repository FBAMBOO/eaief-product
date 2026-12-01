"""Exercise the local approval port and read each result through a separate SQLite source connection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from time import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.approval import ApprovalService, digest, provision, withdraw


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    path=out/"source.sqlite"
    keys={r:Ed25519PrivateKey.generate() for r in ("requester","approver","executor")}
    public={r:key.public_key().public_bytes_raw() for r,key in keys.items()}
    for tenant in ("SIM-A","SIM-B"):
        provision(path,tenant,"source-one",3,7,public)
    instant=[10]
    service=ApprovalService(path,clock=lambda:instant[0])
    checks=[]
    def check(label,actual,expected):
        checks.append(dict(check=label,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            raise AssertionError(checks[-1])
    def rows(sql,args=()):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as read:
            return read.execute(sql,args).fetchall()
    def effect_count():
        return rows("SELECT count(*) FROM approval_effect")[0][0]
    def bundle(op, amendments=None, grant_changes=None):
        request=dict(operation=op,tenant="SIM-A",subject="requester",target="source-one",environment="isolated-sim",
                     revision=7,epoch=3,purpose="bounded-test",effect="append-marker",params={"quantity":1})
        request.update(amendments or {})
        grant=dict(request=digest(request),expires=20,**{"from":5},signer="approver",subject="requester",delegate="executor",max_quantity=2)
        grant.update(grant_changes or {})
        objects=(request,grant,{"approval":digest(grant),"request":digest(request)})
        sig={role+"_signature":keys[role].sign(rfc8785.dumps(obj)) for role,obj in zip(keys,objects)}
        return request,grant,{"request_signature":sig["requester_signature"],"approval_signature":sig["approver_signature"],
                              "dispatch_signature":sig["executor_signature"]}
    def observe(label, values, expected, expected_delta=0, target=service):
        request,grant,sigs=values
        before=effect_count()
        outcome=target.submit(request,grant,**sigs)
        check(label+"/return",outcome,expected)
        check(label+"/source_effect_delta",effect_count()-before,expected_delta)
        if outcome!="unavailable":
            last=rows("SELECT request_sha256,approval_sha256,outcome FROM approval_audit ORDER BY seq DESC LIMIT 1")[0]
            if isinstance(request,dict) and request.get("operation")!="invalid-jcs":
                check(label+"/audit",last,(digest(request),digest(grant),expected))
            if outcome in ("committed","already-committed"):
                true=rows("SELECT target,request_sha256,approval_sha256,quantity FROM approval_effect WHERE tenant=? AND operation=?",
                          (request["tenant"],request["operation"]))
                check(label+"/exactly_one_effect",true,[(request["target"],digest(request),digest(grant),request["params"]["quantity"])])
        return outcome
    original=bundle("shared")
    observe("source commit",original,"committed",1)
    observe("same source replay",original,"already-committed")
    observe("same key other tenant",bundle("shared",{"tenant":"SIM-B"}),"committed",1)
    observe("conflicting input same key",bundle("shared",{"params":{"quantity":2}}),"denied")
    for field,val in (("tenant","SIM-C"),("subject","executor"),("target","source-two"),("environment","other"),
                      ("revision",6),("epoch",2),("purpose","another"),("effect","other"),("params",{"quantity":3}),
                      ("epoch",True),("revision",7.0),("params",{"quantity":True}),("params",{"quantity":1,"extra":"x"})):
        observe("signed request "+field+" "+str(val),bundle("bad", {field:val}),"denied")
    for field,val in (("request","other"),("signer","requester"),("delegate","approver"),("subject","other"),
                      ("max_quantity",True),("max_quantity",11),("expires",10),("from",11),("expires",20.0)):
        observe("signed grant "+field+" "+str(val),bundle("bad",grant_changes={field:val}),"denied")
    for n,param in enumerate(("request_signature","approval_signature","dispatch_signature")):
        b=bundle("wrong key "+str(n))
        b[2][param]=keys["executor" if n!=2 else "requester"].sign(b"not the signed object")
        observe("wrong "+param,b,"denied")
    changed=deepcopy(original)
    changed[0]["operation"]="other"
    observe("edited after request signature",changed,"denied")
    broken=deepcopy(original)
    broken[0].update(operation="invalid-jcs",params={"quantity":float("nan")})
    observe("uncanonicalizable request",broken,"denied")
    instant[0]=True
    observe("invalid source clock",original,"denied")
    instant[0]=20
    observe("expiry prevents replay",original,"denied")
    instant[0]=10
    pending=bundle("pending")
    withdraw(path,"SIM-A","source-one",pending[1])
    observe("specific grant withdrawn",pending,"denied")
    observe("unaffected grant",bundle("another"),"committed",1)
    withdraw(path,"SIM-A","source-one",original[1])
    observe("withdrawn accepted cannot replay",original,"denied")
    with closing(sqlite3.connect(path,isolation_level=None)) as ctl:
        ctl.execute("ALTER TABLE approval_audit RENAME TO offline_audit")
        observe("audit unavailable rolls back the marker",bundle("audit down"),"unavailable")
        ctl.execute("ALTER TABLE offline_audit RENAME TO approval_audit")
        ctl.execute("BEGIN IMMEDIATE")
        ctl.execute("UPDATE approval_policy SET enabled=0,epoch=4 WHERE tenant='SIM-A'")
        entered=Event()
        b=bundle("withdrawal race")
        def waiting():
            entered.set()
            return service.submit(*b[:2],**b[2])
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending_result=pool.submit(waiting)
            assert entered.wait(3)
            ctl.commit()
            check("withdrawal serializes before waiting writer",pending_result.result(),"denied")
        check("withdrawal race no marker",rows("SELECT count(*) FROM approval_effect WHERE operation='withdrawal race'")[0][0],0)
        try:
            provision(path,"SIM-A","source-one",3,7,public)
        except ValueError:
            check("old source version cannot reinstate",True,True)
        else:
            raise AssertionError("source policy accepted a version rollback")
        try:
            provision(path,"SIM-A","source-one",5,8,dict(public,approver=public["requester"]))
        except ValueError:
            check("one principal cannot occupy two roles",True,True)
        else:
            raise AssertionError("source policy accepted the same key twice")
        provision(path,"SIM-A","source-one",5,8,public)
        fresh=bundle("race",{"revision":8,"epoch":5})
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:service.submit(*fresh[:2],**fresh[2]),range(4)))
        check("competing identical submits",sorted(results),["already-committed"]*3+["committed"])
        check("competing source row count",rows("SELECT count(*) FROM approval_effect WHERE tenant='SIM-A' AND operation='race'")[0][0],1)
        check("missed database yields unavailable",ApprovalService(out/"absent.sqlite").submit(*fresh[:2],**fresh[2]),"unavailable")
        check("failed connect creates no source",(out/"absent.sqlite").exists(),False)
        b=bundle("system time",{"epoch":5,"revision":8}, {"from":int(time())-60,"expires":int(time())+60})
        observe("fresh system clock",b,"committed",1,ApprovalService(path))
    def save(p,obj):
        (out/p).write_bytes((json.dumps(obj,indent=2,ensure_ascii=True)+"\n").encode())
    save("checks.json",checks)
    save("public-roles.json",{"roles":{k:v.hex() for k,v in public.items()},"signing":"Ed25519 / RFC8785",
                              "requester":"request","approver":"exact request digest and limited delegation",
                              "executor":"same approved digest and request digest at source"})
    with closing(sqlite3.connect(path)) as ro:
        source_before=ro.execute("SELECT count(*) FROM approval_effect").fetchone()[0]
    stamp=lambda f:sha256(f.read_bytes()).hexdigest()
    card=next(c for c in json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"]=="W02-T02")
    sources=[ROOT/"src/eaief/approval/__init__.py",ROOT/"src/eaief/approval/schema.sql",Path(__file__)]
    save("manifest.json",dict(node_id="W02-T02",producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
        approved_scope_subject="c2b2639d93a1474f64db11efbd6df5b6b08f08cedd7cc018d9f751e124bf8713",
        sources={p.relative_to(ROOT).as_posix():stamp(p) for p in sources},inputs={k:stamp(inputs/k) for k in card["inputs"]},
        evidence={n:stamp(out/n) for n in ("source.sqlite","checks.json","public-roles.json")},assertions=len(checks),effects=source_before,
        scope="One local SQLite append-marker source with three distinct synthetic signing principals, per-tenant trusted role keys, bounded quantity and current source recheck. No external action or production authority.",
        replay="tests/approval/source_gate.py <verified inputs> <new output>"))
    print(len(checks),source_before,stamp(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
