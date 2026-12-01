"""Follow the registered plan change across separate native sessions and reread the actual business rows."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic,sleep

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path[:0]=[str(HERE),str(ROOT/"src"),str(ROOT/"tests/execution")]
from broker_fixture import execution_fixture
from eaief.execution import pin
from source import BoundConditionalSource,SCHEMA,adopt


def run(inputs,pg,out):
    candidate=ROOT/"evidence/W12-T09/isolated-correction-001/manifest.json"
    raw=json.loads(candidate.read_bytes())
    cases=[]
    def check(name,actual,want):
        cases.append(dict(test=name,actual=actual,expected=want,passed=actual==want))
        if actual!=want:raise AssertionError(cases[-1])
    check("exact candidate",sha256(candidate.read_bytes()).hexdigest(),"02c75de1b8927f85f1cde4f0094d29fd02297302f53defec91b8f4634e423b79")
    for name,h in raw["components"].items():check(name,sha256((ROOT/name).read_bytes()).hexdigest(),h)
    for name,h in raw["raw"].items():check(name,sha256((candidate.parent/name).read_bytes()).hexdigest(),h)
    check("replayed complete correction suite",json.loads((out/"replay/manifest.json").read_bytes())["assertions"],25)
    template=next(x["observed"]["execution_action"] for x in json.loads((ROOT/"evidence/W12-T09/attempt-003/trace.json").read_bytes()) if x["step"]=="RUN-14")
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory,execution_fixture(inputs,pg,Path(directory)) as f:
        admin=f["admin"]
        admin.execute(SCHEMA)
        source=f["client"]().source
        port=BoundConditionalSource(source.connect,source.observe,f["tokens"]["site_east","operator"])
        tenant,order="site_east","HOLDOUT-CASE09"
        f["register"](order,value=2)
        admin.execute("UPDATE eaief_exec.targets SET revision=9 WHERE tenant=%s AND id=%s",(tenant,order))
        contract=deepcopy(template)
        contract.update(parameters={"quantity":6},expected_target_version="9",idempotency_key="review-admission-A")
        contract["scope"].update(purpose="bounded-test",resource_ids=[order])
        contract["target_ref"].update(id=order,revision=9)
        contract["expected_effect"].update(target=order,actor="operator",epoch=1,fence=1,after_value=6,before_revision=9,after_revision=10)
        newer=deepcopy(contract)
        newer.update(parameters={"quantity":8},idempotency_key="review-admission-B")
        newer["expected_effect"]["after_value"]=8
        def signed(plan):
            request=f["request"](order,plan["idempotency_key"],value=plan["parameters"]["quantity"],revision=9,plan_sha256=pin(plan))
            ref=f["validated"](request)
            return request,f["approve"](request,ref)
        def observe():
            with f["witness"]() as db:
                role,txn=db.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
                value,rev,head=db.execute("SELECT value,revision,plan_sha256 FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(tenant,order)).fetchone()
                receipts=db.execute("SELECT intent,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision",(tenant,order)).fetchall()
                return dict(role=role,txn=txn,value=value,rev=rev,head=head,receipts=[list(r) for r in receipts])
        a=adopt(admin,f["val"]["registry"],tenant,order,contract)
        old_request,old_approval=signed(contract)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with admin.transaction():
                b=adopt(admin,f["val"]["registry"],tenant,order,newer)
                pending=pool.submit(port.submit,old_request,old_approval)
                until=monotonic()+3
                waiting=0
                while not waiting and monotonic()<until:
                    admin.execute("SELECT pg_stat_clear_snapshot()")
                    waiting=admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pg_backend_pid()=ANY(pg_blocking_pids(pid))").fetchone()[0]
                    if not waiting:sleep(.03)
                check("different source session is actually blocked by head change",waiting>=1,True)
            check("retired registration fails after concurrent change",pending.result(timeout=5),"denied")
        before=observe()
        check("independent witness role / mode",[before["role"],before["txn"]],["m11_observe","on"])
        check("two unchanged business coordinates under new pointer",[before["value"],before["rev"],before["head"],before["receipts"]],[2,9,b,[]])
        req,proof=signed(newer)
        wrong=dict(req,value=5)
        vr=f["validated"](wrong)
        check("fresh independent approval still cannot change the amount",port.submit(wrong,f["approve"](wrong,vr)),"denied")
        check("current concrete plan",port.submit(req,proof),"accepted")
        check("same business intent",port.submit(req,proof),"previous")
        after=observe()
        check("only one applied change",[after["value"],after["rev"],after["head"],after["receipts"]],[8,10,b,[[req["intent"],8,10]]])
        with f["witness"]() as db:
            old=db.execute("SELECT digest FROM eaief_exec.adopted_intents WHERE tenant=%s AND target_id=%s ORDER BY digest",(tenant,order)).fetchall()
        check("both immutable proposals retained",[r[0] for r in old],sorted([a,b]))
    record=dict(subject_sha256=sha256(candidate.read_bytes()).hexdigest(),reviewer="Codex /root/platform",reviewed_at=datetime.now(timezone.utc).isoformat(),
        status="BOUNDED_TECHNICAL_ACCEPT",checks=cases,pre=before,post=after,
        scope="Experiment only. A genuine native PostgreSQL reader waited on the policy update before it rechecked the active plan. No current deployed candidate, release authority or F4 ruling changed.")
    (out/"review.json").write_text(json.dumps(record,indent=2,ensure_ascii=False)+"\n","utf8")
    print(len(cases),sha256((out/"review.json").read_bytes()).hexdigest())


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
