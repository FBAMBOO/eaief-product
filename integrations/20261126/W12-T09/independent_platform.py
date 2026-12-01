"""Observe the actual registered broker factory while a separate administrator changes the source plan."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic,sleep
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE))
from runtime import load_product


def run(build,inputs,pg,out):
    subject=sha256(build.read_bytes()).hexdigest()
    report=json.loads(build.read_bytes())
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(test=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(checks[-1])
    archive=build.parent/report["artifact"]["path"]
    check("materialized original archive",sha256(archive.read_bytes()).hexdigest(),report["artifact"]["sha256"])
    with ZipFile(archive) as z:
        check("no duplicate ZIP members",len(z.namelist()),len(set(z.namelist())))
        for k,v in report["artifact"]["members"].items():check("archived "+k,sha256(z.read(k)).hexdigest(),v)
    with load_product(build) as repo,TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        from adapters.agent.reference.demo import demo
        from eaief.execution import ConditionalSource,adopt,install_contract_schema
        from eaief.reconciliation import Reconciler
        with demo(inputs,pg,Path(tmp)/"host") as env:
            f=env["execution"]; admin=f["admin"]; broker=f["client"]()
            q=env["request"];tenant=q["tenant"];target="QA-INTERNAL-BOUND"
            recon=Reconciler(broker)
            check("registered broker source type",type(broker.source) is ConditionalSource,True)
            check("factory correctly selected new package",Path(sys.modules[ConditionalSource.__module__].__file__).resolve().is_relative_to(repo),True)
            install_contract_schema(admin)
            with f["witness"]() as db:
                row=db.execute("SELECT canonical_body FROM eaief_exec.adopted_intents WHERE tenant=%s AND target_id=%s AND digest=%s",(tenant,q["target"],q["plan_sha256"])).fetchone()
            origin=json.loads(bytes(row[0]))
            f["register"](target,value=3)
            p=deepcopy(origin)
            p.update(parameters={"quantity":4},idempotency_key="qa-capacity-one")
            p["target_ref"]["id"]=target;p["scope"]["resource_ids"]=[target]
            p["expected_effect"].update(target=target,after_value=4)
            v=deepcopy(p);v.update(parameters={"quantity":9},idempotency_key="qa-capacity-two")
            v["expected_effect"]["after_value"]=9
            def authorize(r):
                ref=f["validated"](r)
                return ref,f["approve"](r,ref)
            def witness():
                with f["witness"]() as db:
                    role,mode=db.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
                    state=db.execute("SELECT value,revision,plan_sha256 FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(tenant,target)).fetchone()
                    effects=db.execute("SELECT intent,before_value,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND id=%s ORDER BY revision",(tenant,target)).fetchall()
                    return dict(role=role,mode=mode,state=list(state),effects=[list(x) for x in effects])
            p1=adopt(admin,f["val"]["registry"],tenant,target,p)
            r1=f["request"](target,p["idempotency_key"],value=4,plan_sha256=p1)
            ref,approval=authorize(r1)
            with ThreadPoolExecutor(max_workers=1) as pool:
                with admin.transaction():
                    p2=adopt(admin,f["val"]["registry"],tenant,target,v)
                    pending=pool.submit(broker.submit,r1,ref,approval)
                    until=monotonic()+7;wait=0
                    while not wait and monotonic()<until:
                        admin.execute("SELECT pg_stat_clear_snapshot()")
                        wait=admin.execute("SELECT count(*) FROM pg_stat_activity WHERE pg_backend_pid()=ANY(pg_blocking_pids(pid))").fetchone()[0]
                        if not wait:sleep(.035)
                    check("independently observed lock before the pointer committed",wait>=1,True)
                check("native source rechecks old scope after lock release",pending.result(timeout=20),"denied")
            before=witness()
            check("read-only observer has original value under revised pointer",before,dict(role="m11_observe",mode="on",state=[3,1,p2],effects=[]))
            r2=f["request"](target,v["idempotency_key"],value=9,plan_sha256=p2)
            mismatch=dict(r2,value=8);_,mismatch_proof=authorize(mismatch)
            check("source rejects freshly signed different business amount",broker.source.submit(mismatch,mismatch_proof),"denied")
            check("no mismatched effect",witness(),before)
            verified=authorize(r2)
            check("normal intake correct amount",broker.submit(r2,*verified),"accepted")
            check("fresh broker readback",f["client"]().readback(tenant,v["idempotency_key"])["state"],"verified")
            after=witness()
            check("one independently observed expected effect",after,dict(role="m11_observe",mode="on",state=[9,2,p2],effects=[[v["idempotency_key"],3,9,2]]))
            check("duplicate valid submission stays verified",broker.submit(r2,*verified),"verified")
            check("no duplicate native receipt",witness(),after)
            other=f["client"]("site_west")
            check("other tenant cannot retrieve this receipt",other.status("site_west",v["idempotency_key"]),None)
            check("normal reconciler uses this same broker",recon.broker is broker,True)
    replay=json.loads((out/"replay/verification.json").read_bytes())
    check("separate full functional replay binds the same build",replay["subject_sha256"],subject)
    for name,h in replay["evidence"].items():check("replay raw "+name,sha256((out/"replay"/name).read_bytes()).hexdigest(),h)
    verdict=dict(node_id="W12-T09",subject_path=build.relative_to(ROOT).as_posix(),subject_sha256=subject,
        reviewer_id="Codex /root/platform",producer_id="Codex /root/core",reviewed_at=datetime.now(timezone.utc).isoformat(),
        status="ACCEPTED",scope="Independent engineering review of the isolated integrated package only; formal CASE-05 requires a new permit for this build.",
        checks=checks,replay_assertions=replay["assertions"],replay_sha256=sha256((out/"replay/verification.json").read_bytes()).hexdigest(),
        native_before=before,native_after=after)
    (out/"review.json").write_text(json.dumps(verdict,ensure_ascii=False,indent=2)+"\n","utf8")
    print(subject,len(checks),sha256((out/"review.json").read_bytes()).hexdigest())


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
