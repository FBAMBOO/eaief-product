"""Terminate genuine broker workers at the native commit boundary and reopen both durable sides."""
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from action_cases import Observations, source_evidence, provision_order, rejected, journal, timeout_after_commit
from eaief.budget import BudgetLedger
from eaief.execution import Broker
from eaief.reconciliation import Reconciler


def worker():
    """The dedicated pipe only offers the one intent's normal native port and current M09 read."""
    config=json.loads(sys.stdin.readline())
    def call(name,*args):
        print(json.dumps([name,args]),flush=True)
        return json.loads(sys.stdin.readline())
    class Port:
        def identity(self,tenant):return call("identity",tenant)
        def can_read(self,tenant,target,actor):return call("can_read",tenant,target,actor)
        def submit(self,request,approval):return call("submit",request,approval)
    broker=Broker(Path(config["journal"]),Port(),lambda ref:call("validate",ref))
    rec=Reconciler(broker)
    rec.dispatch(config["request"]["tenant"],config["request"]["intent"],config["validation"],config["approval"])


def cut(f,q,ref,proof,after_commit):
    broker=f["client"]()
    rec=Reconciler(broker)
    rec.prepare(q)
    with subprocess.Popen([sys.executable,"-I","-B",__file__,"--worker"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,encoding="utf8") as process:
        def reply(value):
            process.stdin.write(json.dumps(value)+"\n")
            process.stdin.flush()
        reply(dict(journal=str(broker.path),request=q,validation=ref,approval=proof))
        calls=[]
        try:
            for line in process.stdout:
                name,args=json.loads(line)
                calls.append(name)
                if name=="validate" and args==[ref]:
                    reply(f["val"]["validator"].reopen(ref))
                elif name=="identity" and args==[q["tenant"]]:
                    reply(broker.source.identity(*args))
                elif name=="can_read" and args==[q["tenant"],q["target"],q["actor"]]:
                    reply(broker.source.can_read(*args))
                elif name=="submit" and args==[q,proof]:
                    native_reply=broker.source.submit(*args) if after_commit else None
                    if after_commit and native_reply!="accepted":raise AssertionError("Missing source commit")
                    # The worker committed its local in-flight intent but has no source reply yet.
                    process.kill()
                    code=process.wait(timeout=10)
                    if code==0:raise AssertionError("Expected an actual abnormal worker exit")
                    return dict(pid=process.pid,exit_code=code,native_reply=native_reply,port_calls=calls,
                                source=source_evidence(f,q),core=journal(broker.path))
                else:
                    raise ValueError("Worker requested an unrelated native operation")
            raise RuntimeError("Worker stopped before the subscribed boundary: "+process.stderr.read()[-2000:])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def run(inputs,pg,out):
    audit=Observations("W12-A13",out)
    p,n,r=("T-AC13-"+suffix for suffix in ("P","N","R"))
    with audit.fixture(inputs,pg,p) as f:
        t=f["workspace"]
        broker=f["client"]()
        rec=Reconciler(broker)
        q,v,a=provision_order(f,"W-100","cut-before")
        first=cut(f,q,v,a,False)
        audit.check(p,"worker terminated after durable intent but before native commit",first["source"]["receipts"],[])
        audit.check(p,"unknown handoff cannot be retried as absence",rec.reconcile(q["tenant"],q["intent"]),"unknown_effect")
        audit.check(p,"duplicate after native-absent ambiguity remains stopped",rec.dispatch(q["tenant"],q["intent"],v,a),"unknown_effect")
        audit.check(p,"reopened original stays unchanged",source_evidence(f,q)["state"][:2],[0,7])
        budget=BudgetLedger(t/"workflow.sqlite",t/"workflow-receiver.sqlite")
        budget.initialize({"writes":1})
        prompt=budget.add("approval-pending","Wait for current scope and amount",{"writes":1},actor="operator")
        audit.check(p,"awaiting approval",budget.pause("approval-pending",1,"Confirm exact amount",int(time.time())+60),True)
        audit.check(p,"cancel while waiting",budget.cancel_or_expire("approval-pending",cancel=True),"cancelled")
        audit.check(p,"old approval cannot resume cancelled step",budget.answer("approval-pending",2,prompt,"Confirm exact amount","operator"),False)
        audit.check(p,"no grant for a worker to start the cancelled effect",budget.claim("approval-pending",3,"worker",60),None)
        audit.check(p,"cancel leaves native order unchanged",source_evidence(f,q),first["source"])
        timeout=timeout_after_commit(f,audit,p,"p-timeout")
        done,dv,da=provision_order(f,"p-post-commit","p-cut-after")
        post=cut(f,done,dv,da,True)
        audit.check(p,"positive case worker exited after one native mutation",
                    [len(post["source"]["receipts"]),post["source"]["state"][:2]], [1,[7,8]])
        newer=Reconciler(f["client"]())
        audit.check(p,"old dispatched intent waits before an independent recovery observation",
                    newer.dispatch(done["tenant"],done["intent"],dv,da),"in_flight")
        audit.check(p,"recover post-commit worker by independent source read",newer.reconcile(done["tenant"],done["intent"]),"verified")
        f["admin"].execute("UPDATE eaief_exec.targets SET enabled=false WHERE tenant=%s AND id=%s",(done["tenant"],done["target"]))
        audit.check(p,"permissions rechecked before resuming the original key",
                    rejected(lambda:newer.dispatch(done["tenant"],done["intent"],dv,da)),True)
        undo=done|dict(intent="p-manual-review",operation="compensate",value=0,revision=8,compensates=done["intent"])
        audit.check(p,"compensation withheld after source withdrawal",
                    rejected(lambda:newer.compensate(done["tenant"],done["intent"],undo,f["validated"](undo),None)),True)
        final=source_evidence(f,done)
        audit.check(p,"no later change on the withdrawn source",final,post["source"])
        audit.record(p,dict(before_commit=first,committed_timeout=timeout,after_commit=post,withdrawn_source=final,
                            workflow=budget.inspect(),recovery=rec.status(q["tenant"],q["intent"]),journal=journal(broker.path)))
    with audit.fixture(inputs,pg,n) as f:
        t=f["workspace"]
        broker=f["client"]()
        rec=Reconciler(broker)
        budget=BudgetLedger(t/"workflow.sqlite",t/"workflow-receiver.sqlite")
        budget.initialize({"writes":1})
        q2,v2,a2=provision_order(f,"interrupted-post","cut-after")
        second=cut(f,q2,v2,a2,True)
        audit.check(n,"native committed once before broker process was killed",
                    [second["source"]["state"][:2],len(second["source"]["receipts"])],[[7,8],1])
        audit.check(n,"after native commit incremental worker does not invent verification",broker.status(q2["tenant"],q2["intent"])["state"],"in_flight")
        audit.check(n,"duplicate while no independent post-crash verification",rec.dispatch(q2["tenant"],q2["intent"],v2,a2),"in_flight")
        old,oldref,oldproof=provision_order(f,"stale-fence","old-fence")
        f["admin"].execute("UPDATE eaief_exec.targets SET fence=fence+1 WHERE id=%s",(old["target"],))
        audit.check(n,"native invalidates stale fence",broker.submit(old,oldref,oldproof),"denied")
        audit.check(n,"zero effects with stale fence",source_evidence(f,old)["receipts"],[])
        budget.add("already-handed","Bound source order "+q2["intent"],{"writes":1},actor="operator")
        fence=budget.claim("already-handed",1,"worker",60)
        audit.check(n,"workflow persists handed-off source key",budget.start_effect("already-handed","worker",fence,q2["intent"]),True)
        audit.check(n,"cancellation with an in-flight effect awaits reconciliation",budget.cancel_or_expire("already-handed",cancel=True),"reconciling")
        audit.check(n,"restart with independent source receipt",Reconciler(f["client"]()).reconcile(q2["tenant"],q2["intent"]),"verified")
        undo=q2|dict(intent="unapproved-compensation",operation="compensate",value=0,revision=8,compensates=q2["intent"])
        uv=f["validated"](undo)
        wrong=f["approve"](undo,uv,tenant="site_west")
        audit.check(n,"compensation requires a separate current scoped authorization",rec.compensate(q2["tenant"],q2["intent"],undo,uv,wrong),"compensation_failed")
        audit.check(n,"old fence, cancellation and failed compensation preserve the one source effect",source_evidence(f,q2),second["source"])
        audit.record(n,dict(post_commit=second,workflow=budget.inspect(),source=source_evidence(f,q2),compensation=rec.status(undo["tenant"],undo["intent"])))
    with audit.fixture(inputs,pg,r) as f:
        broker=f["client"]()
        rec=Reconciler(broker)
        q3,v3,a3=provision_order(f,"revoked-after-commit","cut-then-revoke")
        third=cut(f,q3,v3,a3,True)
        verified=Reconciler(f["client"]()).reconcile(q3["tenant"],q3["intent"])
        audit.check(r,"durable orphaned command reconciled by independent source reader",verified,"verified")
        f["admin"].execute("UPDATE eaief_exec.targets SET enabled=false WHERE id=%s",(q3["target"],))
        audit.check(r,"no resumed dispatch after source withdraws delegation",rejected(lambda:rec.dispatch(q3["tenant"],q3["intent"],v3,a3)),True)
        reversal=q3|dict(intent="no-rights-reversal",operation="compensate",value=0,revision=8,compensates=q3["intent"])
        rv=f["validated"](reversal)
        audit.check(r,"unavailable source prevents compensation",rejected(lambda:rec.compensate(q3["tenant"],q3["intent"],reversal,rv,None)),True)
        audit.check(r,"native business effect once after withdrawal",source_evidence(f,q3),third["source"])
        audit.record(r,dict(post_commit=third,reconciled_before_withdrawal=verified,source_after_withdrawal=source_evidence(f,q3),journal=journal(broker.path)))
    audit.seal(Path(__file__))


if __name__=="__main__":
    if sys.argv[1:]==["--worker"]:
        worker()
    else:
        run(*(Path(v).resolve() for v in sys.argv[1:]))
