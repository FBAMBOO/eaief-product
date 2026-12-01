"""Independently exercise persisted revisions, mid-tokenization authority and packet readback."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from context_fixture import authority
from eaief.context import ContextService


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    c=json.loads((inputs/"E2/context/evidence/fixtures.json").read_bytes())[1]
    task=c["case"]
    checks=[]
    def test(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
    def blocked(fn):
        try:fn()
        except (ValueError,PermissionError):return True
        return False
    path=out/"contexts.sqlite"
    with authority(inputs,pg,out,[c]) as a:
        def service(tokenize):
            return ContextService(a["catalog"],a["gate"],path,tokenize,a["resolve_credential"])
        svc=service(lambda _:list(range(8)))
        ref=svc.prepare(task,c["question"],"reference")
        trusted=svc.reopen(ref)["context"]
        test("repr includes only requested tenant",all(x["tenant"]==ref["tenant"] for x in trusted["evidence_refs"]),True)
        def store(obj):
            with closing(sqlite3.connect(path)) as db,db:
                db.execute("UPDATE contexts SET package=? WHERE id=? AND revision=?",(json.dumps(obj).encode(),ref["id"],ref["revision"]))
        for column,value in (("task_id","unregistered task"),("pinned_refs",[]),("evidence_refs",[])):
            store(dict(trusted,**{column:value}))
            try:
                ctx=svc.reopen(ref)["context"]
            except (ValueError,PermissionError):ctx=trusted
            test("damaged formal "+column+" not served",ctx[column],trusted[column])
            store(trusted)
        def withdraw(_):
            a["gate_db"].execute("UPDATE grants SET enabled=0 WHERE task=?",(task,))
            return list(range(8))
        test("revocation during tokenization",blocked(lambda:service(withdraw).deliver(ref)),True)
        test("nothing delivered after revocation",len(a["receiver"]),0)
        a["gate_db"].execute("UPDATE grants SET enabled=1 WHERE task=?",(task,))
        receipt=svc.deliver(ref)
        test("new live authorization exact physical body",receipt["body_sha256"],a["receiver"][0]["sha256"])
        test("immutable source reopens",svc.reopen(ref)["documents"]==service(lambda _:[]).reopen(ref)["documents"],True)
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    print(sum(c["passed"] for c in checks),len(checks))


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
