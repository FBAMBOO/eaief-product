"""Check native governance rows when source grants, attestations or trusted request envelopes change."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/ui")]
from knowledge_fixture import KnowledgeFixture


def run(inputs,out):
    f=KnowledgeFixture(inputs,out)
    view=f.view
    doc,raw,val,app=f.proposal("rule")
    f.proposal("out-of-tenant","site_west")
    current=lambda role:dict(tenant="site_east",actor=role,role=role)
    proof={"verify":val,"accept":app}
    checks=[]
    def check(k,e,a):
        checks.append(dict(case=k,expected=e,actual=a,passed=e==a))
        if e!=a:raise AssertionError(checks[-1])
    def refused(k,fn):
        try:fn()
        except (PermissionError,ValueError):check(k,True,True)
        else:check(k,True,False)
    row=view.list(current("author"))[0]
    ident=row["id"]
    def action(role,op,revision,params=None):
        default=dict(reason="SIM independent holdout")
        if op in proof:default["proof_ref"]=proof[op]
        return view.execute(current(role),op,ident,revision,default if params is None else params)
    refused("mismatched host actor",lambda:view.list(dict(tenant="site_east",actor="reader",role="security")))
    refused("unapproved trusted-state field",lambda:action("author","submit",1,{"reason":"SIM","state":"active"}))
    refused("whitespace-only reason",lambda:action("author","submit",1,{"reason":" "}))
    check("new candidate state","candidate",action("author","submit",1)["state"])
    refused("verifier cannot self publish",lambda:action("verifier","publish",2))
    refused("native approval cannot be used as validation",lambda:action("verifier","verify",2,{"reason":"SIM","proof_ref":app}))
    check("authority-backed verification","verified",action("verifier","verify",2)["state"])
    check("authority-backed acceptance","accepted",action("business_approver","accept",3)["state"])
    start=Barrier(2)
    def competing(i):
        start.wait(timeout=5)
        try:return action("publisher","publish",4)["state"]
        except ValueError:return "stale"
    with ThreadPoolExecutor(max_workers=2) as pool:check("one concurrent publication",["active","stale"],sorted(pool.map(competing,range(2))))
    check("native eligible publication",["active"],[v["state"] for v in view.list(current("reader"))])
    with closing(sqlite3.connect(f.native.auth)) as db,db:
        db.execute("UPDATE attestations SET live=0 WHERE tenant='site_east' AND kind='approval'")
    check("withdrawn approval shown as incomplete to governance",["partial"],[v["state"] for v in view.list(current("security"))])
    check("withdrawn approval hidden from normal operational reader",[],view.list(current("reader")))
    check("operator can revoke incomplete source binding","revoked",action("security","revoke",5)["state"])
    check("full immutable state chain",["raw","candidate","verified","accepted","active","revoked"],[r[1] for r in f.observe("rule")])
    check("no foreign key leaks",False,any("out-of-tenant" in json.dumps(v) for v in view.list(current("security"))))
    (out/"checks.jsonl").write_text("".join(json.dumps(r)+"\n" for r in checks),encoding="utf8")
    print(len(checks))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
