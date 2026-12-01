"""Exercise the original approval, changed-state and exact-duplicate claims on isolated orders."""
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from action_cases import Observations, source_evidence, provision_order, rejected, journal, timeout_after_commit
from eaief.execution import pin
from eaief.reconciliation import Reconciler
from run_case import negative_controls


def run(inputs,pg,out,binding):
    audit=Observations("W12-A12",out,binding)
    p,n,r=("T-AC12-"+suffix for suffix in ("P","N","R"))
    with audit.fixture(inputs,pg,p) as f:
        broker=f["client"]()
        rec=Reconciler(broker)
        q,ref,apr=provision_order(f,"W-100","approved-effect")
        before=source_evidence(f,q)
        audit.check(p,"fixture order revision 7",before["state"][:2],[0,7])
        audit.check(p,"unsigned source action",rejected(lambda:broker.submit(q,ref,{})),True)
        audit.check(p,"altered scope is refused",rejected(lambda:broker.submit(q|{"environment":"other-SIM"},ref,apr)),True)
        audit.check(p,"changed parameter has no matching independent validation",rejected(lambda:broker.submit(q|{"value":6},ref,apr)),True)
        audit.check(p,"different requested revision lacks current matching approval",rejected(lambda:broker.submit(q|{"revision":8},ref,apr)),True)
        expired,ev,_=provision_order(f,"p-expiry","p-expired-approval")
        expired_sig=f["approve"](expired,ev,changes={"until":int(time.time())-1})
        audit.check(p,"expired signed native approval denied at the source",broker.submit(expired,ev,expired_sig),"denied")
        stale,sv,sa=provision_order(f,"p-version","p-prior-version")
        f["admin"].execute("UPDATE eaief_exec.targets SET revision=8 WHERE tenant=%s AND id=%s",(stale["tenant"],stale["target"]))
        audit.check(p,"source version change invalidates actual outstanding approval",broker.submit(stale,sv,sa),"denied")
        denied_sources={request["intent"]:source_evidence(f,request) for request in (expired,stale)}
        audit.check(p,"no source effect from expiration or version change",[len(s["receipts"]) for s in denied_sources.values()],[0,0])
        audit.check(p,"no unauthorized native receipt",source_evidence(f,q),before)
        audit.check(p,"pre-registered source state",rec.prepare(q),"prepared")
        audit.check(p,"transport acceptance",broker.submit(q,ref,apr),"accepted")
        audit.check(p,"source response alone does not upgrade state",broker.status(q["tenant"],q["intent"])["state"],"accepted")
        after=source_evidence(f,q)
        audit.check(p,"exact one signed effect and version",[after["state"][:2],len(after["receipts"]),after["receipts"][0][2:4]],[[7,8],1,[pin(q),pin(apr["body"])]])
        audit.check(p,"independent readback promotes to verified",rec.reconcile(q["tenant"],q["intent"]),"verified")
        audit.record(p,dict(request=q,validation=ref,proof=apr,before=before,after=after,status=broker.status(q["tenant"],q["intent"]),
                            denied_sources=denied_sources,expired_approval=expired_sig))
    with audit.fixture(inputs,pg,n) as f:
        broker=f["client"]()
        rec=Reconciler(broker)
        q,ref,apr=provision_order(f,"W-100","approved-effect")
        initial=source_evidence(f,q)
        different=q|{"intent":"independently-signed-other-order"}
        validated=f["validated"](different)
        distinct_proof=f["approve"](different,validated)
        distinct_state=broker.submit(different,validated,distinct_proof)
        distinct_readback=source_evidence(f,q)
        audit.check(n,"the native current order rejects a separately signed request for a different business identifier",distinct_state,"denied")
        audit.check(n,"distinct signer-approved order did not change the registered native order",distinct_readback,initial)
        audit.check(n,"changed parameter cannot consume original approval",rejected(lambda:broker.submit(q|{"value":6},ref,apr)),True)
        audit.check(n,"changed environment cannot consume original approval",rejected(lambda:broker.submit(q|{"environment":"alternate-SIM"},ref,apr)),True)
        audit.check(n,"before the authorized comparison, changed requests have no effect",source_evidence(f,q),initial)
        audit.check(n,"own immutable intent prepared",rec.prepare(q),"prepared")
        audit.check(n,"own comparison order committed once",broker.submit(q,ref,apr),"accepted")
        audit.check(n,"local original current independent readback",rec.reconcile(q["tenant"],q["intent"]),"verified")
        branches={}
        negative_controls(f,broker,q,ref,apr,branches,lambda name,got,want:audit.check(n,name,got,want))
        q2,ref2,a2=provision_order(f,"race-epoch","changed-epoch")
        f["admin"].execute("UPDATE eaief_exec.targets SET epoch=epoch+1 WHERE id=%s",(q2["target"],))
        audit.check(n,"real source epoch changed following approval",broker.submit(q2,ref2,a2),"denied")
        audit.check(n,"denied epoch exact effect count",source_evidence(f,q2)["receipts"],[])
        expired,ev,_=provision_order(f,"expired","expired-grant")
        audit.check(n,"current source clock refuses expired token",broker.submit(expired,ev,f["approve"](expired,ev,changes={"until":int(time.time())-1})),"denied")
        timeout=timeout_after_commit(f,audit,n,"n-unknown")
        audit.record(n,dict(negative=branches,epoch=source_evidence(f,q2),expired=source_evidence(f,expired),
                            scope_checks_initial=initial,distinct_signed_request=different,distinct_approval=distinct_proof,
                            distinct_status=distinct_state,distinct_readback=distinct_readback,journal=journal(broker.path),
                            unknown_reconciliation=timeout))
    with audit.fixture(inputs,pg,r) as f:
        broker=f["client"]()
        rec=Reconciler(broker)
        q,ref,apr=provision_order(f,"W-100","approved-effect")
        audit.check(r,"own immutable intent prepared",rec.prepare(q),"prepared")
        audit.check(r,"own normal order accepted",broker.submit(q,ref,apr),"accepted")
        audit.check(r,"own normal order independently verified",rec.reconcile(q["tenant"],q["intent"]),"verified")
        after=source_evidence(f,q)
        old,vr,ap=provision_order(f,"new-state","immutable-key")
        f["admin"].execute("UPDATE eaief_exec.targets SET revision=8 WHERE id=%s",(old["target"],))
        audit.check(r,"revision after owner's sign-off does not submit old request",broker.submit(old,vr,ap),"denied")
        audit.check(r,"same key after denied request only reopens recorded result",f["client"]().submit(old,vr,ap),"denied")
        audit.check(r,"same successful request returns its historical status",f["client"]().submit(q,ref,apr),"verified")
        audit.check(r,"zero native effects on rolled revision",source_evidence(f,old)["receipts"],[])
        audit.check(r,"one original success after all exact replays",source_evidence(f,q),after)
        audit.record(r,dict(revised=source_evidence(f,old),successful=source_evidence(f,q),journal=journal(broker.path)))
    audit.seal(Path(__file__))


if __name__=="__main__":
    raise SystemExit("Start this scenario through the version-bound AC-12 retest driver.")
