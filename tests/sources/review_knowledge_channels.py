"""Independent original-byte, source-version and contradictory-evidence checks for S06–S08."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import shutil
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/sources")]
from scoped_fixture import scoped_fixture
from knowledge_channels import fixture
from adapters.source.scoped import Unavailable


def run(kind,inputs,pg,replay,out,attempt):
    out.mkdir(parents=True,exist_ok=False)
    work=out/"holdout"
    work.mkdir()
    checks=[]
    def observe(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
    def sql(path,statement,args=()):
        with closing(sqlite3.connect(path)) as db,db:
            db.execute(statement,args)
    def fetch():
        try:
            return port.call("fetch",key)
        except Unavailable:
            return None
    key,event,policy,_=fixture(kind,work)
    with scoped_fixture(inputs,pg,work,kind,policy=policy) as (cat,ledger,set_grant,_,_):
        ledger.event("site_east",key,1,event,acl=["analyst"])
        port=import_module("adapters.source.class_"+str(int(kind[1:]))).open_source(cat,work)
        if kind=="S06":
            native=work/"document.txt"
            raw="Multibytes\r\n Title\f Page II\r\n Second Nature Sector\r\n".encode()
            native.write_bytes(raw)
            bound={"documents":{key:{"path":native.name,"revision":1,"sha256":sha256(raw).hexdigest()}}}
            set_grant(2,policy=bound)
            result=fetch()
            observe("UTF-8 original physical byte range",raw[result["byte_start"]:result["byte_end"]].decode(),"Second Nature Sector")
            observe("plain text status",result["kind"],"untrusted_text")
            bound["documents"][key]["sha256"]="a"*64
            set_grant(3,policy=bound)
            observe("wrong native digest",fetch(),None)
            set_grant(4,False)
        elif kind=="S07":
            path=work/"episodes.sqlite"
            observe("new subject counterparty",fetch()["task"],"task-A")
            sql(path,"UPDATE confirmations SET evidence='other source'")
            observe("substituted source reference",fetch(),None)
            sql(path,"UPDATE confirmations SET evidence=''")
            sql(path,"UPDATE episodes SET evidence=''")
            observe("empty matching references provide no verified source",fetch(),None)
            set_grant(2,False)
        else:
            path=work/"issues.sqlite"
            observe("discussion initially",fetch()["status"],"discussion")
            sql(path,"INSERT INTO decisions SELECT tenant,issue_id,message_id,revision,message_sha256,'approved',0 FROM messages")
            observe("native decision added",fetch()["status"],"formal_decision")
            sql(path,"INSERT INTO decisions SELECT tenant,issue_id,message_id,revision,message_sha256,'denied',0 FROM messages")
            conflict=fetch()
            observe("contradictory live issue decisions",bool(conflict and conflict["status"]=="formal_decision"),False)
            set_grant(2,False)
        observe("delegation withdrawn",fetch(),None)
    subject=ROOT/"evidence"/("W04-"+kind)/attempt/"manifest.json"
    manifest=json.loads(subject.read_bytes())
    pin=lambda p:sha256(p.read_bytes()).hexdigest()
    for name,expected in manifest["components"].items():
        observe("product:"+name,pin(ROOT/name),expected)
    for name,expected in manifest["evidence"].items():
        observe("archived:"+name,pin(subject.parent/name),expected)
    for name,expected in manifest["inputs"].items():
        observe("signed:"+name,pin(inputs/name),expected)
    full=json.loads((replay/"checks.json").read_bytes())
    observe("full independent replay",sum(r["passed"] for r in full),manifest["checks"])
    for name in ("checks.json","manifest.json"):
        shutil.copyfile(replay/name,out/("replay-"+name))
    (out/"holdouts.json").write_bytes(json.dumps(checks,ensure_ascii=False,indent=2).encode())
    failed=[r["case"] for r in checks if not r["passed"]]
    review=dict(node_id="W04-"+kind,producer_id="Codex /root/core",reviewer_id="Codex /root/platform",
                reviewed_at=datetime.now(timezone.utc).isoformat(),status="REWORK" if failed else "ACCEPTED",
                subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=pin(subject),
                full_replay=len(full),additional_checks=len(checks),failures=failed,
                raw={p.relative_to(out).as_posix():pin(p) for p in sorted(out.rglob("*")) if p.is_file()},
                limits=manifest["limitations"])
    (out/"review.json").write_bytes(json.dumps(review,ensure_ascii=False,indent=2).encode())
    print(kind,review["status"],failed)


if __name__=="__main__":
    run(sys.argv[1],*(Path(a).resolve() for a in sys.argv[2:6]),sys.argv[6])
