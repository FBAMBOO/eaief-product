"""Peer review using two unrelated knowledge subjects and third-party observation."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/ui")]
from knowledge_fixture import KnowledgeFixture


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,got,want):
        checks.append(dict(case=case,observed=got,expected=want,passed=got==want))
        if got!=want:raise AssertionError(checks[-1])
    with TemporaryDirectory() as tmp:
        f=KnowledgeFixture(inputs,Path(tmp)/"source")
        docs={key:f.proposal(key) for key in ("independent-east-a","independent-east-b")}
        svc=f.view
        p=lambda role:dict(tenant="site_east",actor=role,role=role)
        ids={row["knowledge_id"]:row["id"] for row in svc.list(p("author"))}
        first,second=docs
        def op(role,name,key,version,proof=None):
            params={"reason":"Scoped independent check: "+key}
            if proof is not None:params["proof_ref"]=proof
            try:return svc.execute(p(role),name,ids[key],version,params)["state"]
            except (PermissionError,ValueError):return "refused"
        for key in docs:check(key+" intake",op("author","submit",key,1),"candidate")
        check("cross-wired proof refused",op("verifier","verify",first,2,docs[second][2]),"refused")
        check("correct proof verifies independently",op("verifier","verify",first,2,docs[first][2]),"verified")
        check("foreign acceptance refused",op("business_approver","accept",first,3,docs[second][3]),"refused")
        check("unpublished subjects absent from reader",svc.list(p("reader")),[])
        check("original isolated acceptance",op("business_approver","accept",first,3,docs[first][3]),"accepted")
        check("independent publication",op("publisher","publish",first,4),"active")
        check("reader sees explicit single subject",[r["knowledge_id"] for r in svc.list(p("reader"))],[first])
        check("native second subject did not advance",[r[1] for r in f.observe(second)],["raw","candidate"])
        check("withdraw one subject",op("security","revoke",first,5),"revoked")
        check("withdrawal removed only eligible result",svc.list(p("reader")),[])
        (out/"controls.json").write_text(json.dumps(checks,indent=2),"utf8")
    print(len(checks),"independent knowledge controls matched")

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))