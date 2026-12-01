"""Supplementary U03 review against a distinct native authorization store and current PostgreSQL witnesses."""
from contextlib import ExitStack,closing
from pathlib import Path
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from information_fixture import register_information
from eaief.ui import Stale


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False);checks=[]
    def ck(k,a,b):checks.append(dict(case=k,actual=a,expected=b,passed=a==b))
    with TemporaryDirectory(prefix="eaief-u03-peer-",ignore_cleanup_errors=True) as temp,ExitStack() as stack:
        v,people,obs=register_information(stack,inputs,pg,Path(temp)/"source")
        p=dict(tenant="site_east",actor="info-verifier",role=people["info-verifier"]);k="relation/net-reconciliation"
        rev=next(r["revision"] for r in v.list(p) if r["id"]==k)
        def invoke(op,args,version=rev,actor=p):
            try:return "ok",v.execute(actor,op,k,version,args)["summary"]
            except PermissionError:return "denied",None
            except Stale:return "stale",None
            except ValueError:return "invalid",None
        for n in (None,-1,True,False," 12",[],1000000000000):
            ck("invalid knowledge time "+repr(n),invoke("mapping",{"known_at":n})[0],"invalid")
        ck("invalid stale numeric alias",invoke("mapping",{},True)[0],"stale")
        ck("an explicit new date stays unresolved",invoke("mapping",{"as_of":50})[0],"denied")
        ck("outside tenant",invoke("mapping",{},actor=dict(p,tenant="site_west"))[0],"denied")
        raw=invoke("evidence",{})[1]
        ck("native two independent expected roots",len(raw["roots"]),2)
        def permit(value):
            with closing(sqlite3.connect(obs["authority"])) as db,db:
                db.execute("UPDATE explorer_grants SET evidence=? WHERE actor=?",(value,p["actor"]))
        original=v._fact
        for action in ("evidence","resolve_conflict","mapping"):
            permit(1);calls=[]
            def live_fact(item,at):
                result=original(item,at);calls.append(at)
                if len(calls)==3:permit(0)
                return result
            v._fact=live_fact
            args={"root":raw["roots"][0],"reason":"independent native review"} if action=="resolve_conflict" else {}
            code,got=invoke(action,args)
            if action=="mapping":
                ck("fresh evidence permission before root release",code!="ok" or isinstance(got.get("roots"),int),True)
            elif action=="evidence":ck("native evidence was withdrawn before reply",code in ("denied","stale"),True)
            else:
                ck("adjudication lost its evidence grant",code in ("denied","stale"),True)
                with closing(sqlite3.connect(obs["decisions"])) as db,db:
                    ck("no choice committed after evidence revocation",db.execute("SELECT count(*) FROM choices").fetchone()[0],0)
                    db.execute("DELETE FROM choices")
            v._fact=original
    (out/"checks.json").write_text(json.dumps(checks,indent=2),"utf8")
    print(len(checks),[c["case"] for c in checks if not c["passed"]])

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
