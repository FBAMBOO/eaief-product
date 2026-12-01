"""Independent readback of the local host's HTTP handoff and narrower second session."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from adapters.agent.reference.sdk import HostClient

def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def ck(k,a,e):checks.append(dict(case=k,actual=a,expected=e,passed=a==e))
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp,demo(inputs,pg,Path(tmp)) as env,serve(env["host"]) as http:
        first,second=env["tokens"]["agent-one"],env["tokens"]["agent-two"]
        def call(t,op=None,**args):return HostClient(http["port"],t).request(op,args or None)
        def receipts():
            with closing(sqlite3.connect(env["sink"]["sink"].resolve().as_uri()+"?mode=ro",uri=True)) as db:
                return [(json.loads(d),p) for d,p in db.execute("select bytes,peer from receive order by id")]
        ck("initial sink",receipts(),[])
        ck("read by recipient",call(second,"resume_task",generation=1,fields=["checkpoint_revision"])["body"]["projection"],
           {"checkpoint_revision":env["state"]["revision"]})
        ck("a read did not deliver",receipts(),[])
        def submit(_):return call(first,"handoff_task",generation=1,fields=["checkpoint_revision"],recipient="agent-two",key="simultaneous-key")
        with ThreadPoolExecutor(2) as workers:
            result=list(workers.map(submit,range(2)))
        ck("one accepted concurrent repeated handoff",sum(r["body"].get("status")=="sent" for r in result),1)
        seen=receipts()
        ck("physical receiver has precisely one handoff",len(seen),1)
        ck("mTLS peer witness",all(len(peer)==64 for _,peer in seen),True)
        ck("receiver field minimization",all(set(body)=={"approved_value","delivery_id"} for body,_ in seen),True)
        cap=call(second)["body"]["operations"]
        ck("independent recipient cannot inherit sender probe",cap.get("handoff_task")=="available",False)
        new=secrets.token_urlsafe(32)
        env["enroll"]("agent-two",new,2,dict(env["profiles"]["agent-two"],fields=["checkpoint_revision"]))
        ck("old recipient session superseded",call(second)["code"],403)
        ck("prior generation refused on new session",call(new,"resume_task",generation=1,fields=["checkpoint_revision"])["code"],403)
        ck("narrow fresh resume",call(new,"resume_task",generation=2,fields=["checkpoint_revision"])["code"],200)
        ck("new role cannot disclose plan",call(new,"resume_task",generation=2,fields=["plan_kind"])["code"],403)
        ck("reauthentication did not create a new delivery",len(receipts()),1)
        env["enroll"]("agent-two",secrets.token_urlsafe(32),3,dict(env["profiles"]["agent-two"],operations=["resume_task"]))
        ck("sender sees recipient projection grant withdrawal",call(first)["body"]["operations"]["handoff_task"],"unmeasured")
        result=call(first,"handoff_task",generation=1,fields=["checkpoint_revision"],recipient="agent-two",key="after-rights-change")
        ck("handoff respects current recipient operation",result["code"],403)
        ck("no physical delivery after narrowing recipient",len(receipts()),1)
        (out/"receiver.json").write_text(json.dumps(seen,indent=2),encoding="utf8")
    (out/"controls.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    print(len(checks),[r["case"] for r in checks if not r["passed"]])
    return int(not all(r["passed"] for r in checks))

if __name__=="__main__":sys.exit(run(*(Path(p).resolve() for p in sys.argv[1:])))
