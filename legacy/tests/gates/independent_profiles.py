"""Exercise isolated model proposals, abstention and current delegation against a distinct TaskSpec."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.gates.profiles import ProfileGate,encoded,sha


def run(verified,replay,out,attempt):
    sys.path.insert(0,str(verified/"F11/f1/p04"))
    import gate as signed
    import run as source
    out.mkdir(parents=True,exist_ok=False)
    authority=out/"authority.sqlite"
    ledger=out/"reports.sqlite"
    token="local-review-duties"
    port=ProfileGate(verified,authority,ledger,token=token,clock=lambda:100)
    with closing(sqlite3.connect(authority)) as db:
        db.executescript((ROOT/"src/eaief/gates/profiles/authority.sql").read_text())
    checks=[]
    def check(label,result,expected):
        checks.append(dict(case=label,actual=result,expected=expected,passed=result==expected))
    def put(stage,doc):
        b=doc["binding"]
        with closing(sqlite3.connect(authority)) as db,db:
            k=(b["tenant"],b["subject"],b["task"],stage)
            db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?) ON CONFLICT DO UPDATE SET serial=serial+1,document=excluded.document",(*k,encoded(doc)))
            db.execute("INSERT OR IGNORE INTO grants VALUES(?,?,?,?,?,1,200)",(sha(token),*k))
    def data(stage):
        b=signed.Binding(tenant="other-sim",subject="alice",task="reviewed",stage=stage)
        fixture=source.fixture(["CAP-03"],stage,dict.fromkeys(signed.DIMENSIONS,3),b)
        return {k:v for k,v in fixture.items() if k not in ("registry","binding")}|{"binding":asdict(b)}
    def decide(stage,**kw):
        return port.evaluate("reviewed",stage,**kw)
    doc=data("G1")
    put("G1",doc)
    a=decide("G1")
    check("separate TaskSpec meets all independent hard sources",a["decision"],"Ready")
    check("unchanged decision receipt stable",decide("G1")["receipt_id"],a["receipt_id"])
    floor=list(signed.select(port.registry,doc["caps"],"G1").values())
    forged=deepcopy(floor)
    chosen=next(v for v in forged if v["evidence_rule"]["min_independent_roots"]==1)
    chosen["evidence_rule"]["min_independent_roots"]=True
    check("typed minimum root count substitution is blocked",decide("G1",proposal=forged)["decision"],"Blocked")
    doc["vector"][next(iter(signed.DIMENSIONS))]=True
    put("G1",doc)
    report=decide("G1")
    check("uncertain risk stays maximum",[report["risk"],report["risk_unknown"]],[3,True])
    doc=data("G7")
    doc["facts"]["learning_requested"]=False
    doc["na_grant"]=dict(binding=deepcopy(doc["binding"]),issuer="M10",reason="no-learning",expires=175)
    put("G7",doc)
    check("valid bound abstention",decide("G7")["decision"],"NotApplicable")
    doc["na_grant"]["binding"]["revision"]=True
    put("G7",doc)
    check("boolean task revision cannot exempt an obligation",decide("G7")["decision"],"Blocked")
    def revoke():
        with closing(sqlite3.connect(authority)) as db,db:
            db.execute("UPDATE grants SET enabled=0 WHERE stage='G1'")
    original=port._decision
    def withdraw(*args):
        result=original(*args)
        revoke()
        return result
    port._decision=withdraw
    try:decide("G1")
    except PermissionError:revoked=True
    else:revoked=False
    check("current authority withdrawn during evaluation",revoked,True)
    subject=ROOT/"evidence/W05-T02"/attempt/"manifest.json"
    m=json.loads(subject.read_bytes())
    pin=lambda p:sha256(p.read_bytes()).hexdigest()
    for name,expected in m["sources"].items():check(name,pin(ROOT/name),expected)
    for name,expected in m["inputs"].items():check(name,pin(verified/name),expected)
    for name,expected in m["raw"].items():check(name,pin(subject.parent/name),expected)
    original_checks=[json.loads(line) for line in (subject.parent/"checks.jsonl").read_bytes().splitlines()]
    new_checks=[json.loads(line) for line in (replay/"checks.jsonl").read_bytes().splitlines()]
    check("full independent assertion count",len(new_checks),m["counts"]["checks"])
    check("all original results compare",new_checks==original_checks,True)
    (out/"full-replay.jsonl").write_bytes((replay/"checks.jsonl").read_bytes())
    (out/"holdouts.json").write_bytes(json.dumps(checks,indent=2).encode())
    failures=[r["case"] for r in checks if not r["passed"]]
    report=dict(node_id="W05-T02",subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=pin(subject),
                producer_id="Codex /root/core",reviewer_id="Codex /root/platform",reviewed_at=datetime.now(timezone.utc).isoformat(),
                status="REWORK" if failures else "ACCEPTED",full_replay=len(new_checks),additional_checks=len(checks),failures=failures,
                evidence={p.name:pin(p) for p in out.iterdir() if p.is_file()})
    (out/"review.json").write_bytes(json.dumps(report,indent=2).encode())
    print(report["status"],failures)


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:4]),sys.argv[4])
