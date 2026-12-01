"""Verify ordinary owner cancellations against the publisher journal and the recipient's saved workbooks."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rfc8785
from verify_system_observed import connection,finish
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable
from verify_system_subscription_withdrawal_031 import receipts

BASE=OUT.parent/"remediation-031/subscriber-audit-component"


def reconcile():
    [endpath]=[p for p in (BASE/"cancellation-overlap").glob("attempt-*/end.json") if read(p)["code"]==0]
    folder=endpath.parent
    end=read(endpath)
    reg=read(checked(end["registration"]))
    assert reg["candidate"]==end["candidate"]==ref(BASE/"candidate/EAIEF-REF.zip")
    assert reg["registered_at"]<=end["started_at"]<=end["ended_at"]
    for link in [reg["driver"],*end["raw"]]:
        checked(link)
    keys=reg["subscriptions"]
    assert len(set(keys))==len(keys)==100 and reg["control"]=="control"
    calls=[json.loads(line) for line in (folder/"calls.jsonl").read_bytes().splitlines()]
    ops=[json.loads(line) for line in (folder/"owner.jsonl").read_bytes().splitlines()]
    assert [(r["group"],r["action"]) for r in ops]==[(g,op) for g in range(20) for op in ("cancel","restore")]
    with connection(folder/"owner-final.sqlite") as db:
        archive=list(db.execute("SELECT tenant,actor,team,subscription FROM report_subscription"))
        identities={(t,a,tm) for t,a,tm,k in archive}
        [(tenant,actor,team)]=list(identities)
        assert {k for t,a,tm,k in archive}==set(keys)|{"control"}
    with connection(folder/"publisher.sqlite") as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        journal={(t,k,s):(r,i,h) for t,k,s,r,i,h in db.execute("SELECT * FROM sent_subscription")}
        refusals=list(db.execute("SELECT occurred_at,scope_sha256,reason FROM subscription_denial ORDER BY seq"))
        releases=list(db.execute("SELECT seq,next,verb FROM changes ORDER BY seq"))
    assert [r[0] for r in releases]==[1,2] and all(r[2]=="deploy" for r in releases)
    initial=receipts(folder/"initial-inbox.sqlite")
    final=receipts(folder/"recipient.sqlite")
    assert set(initial)=={(tenant,k,1) for k in ["control",*keys]}
    assert set(final)==set(journal)=={(tenant,k,i) for k in ["control",*keys] for i in (1,2)}
    assert all(final[k]==v for k,v in initial.items())
    for k,(recipient,version,image,sha,at) in final.items():
        assert (recipient,image,sha)==journal[k] and version=="v"+str(k[2]) and image==releases[k[2]-1][1]
    expected=[("initial",k) for k in ["control",*keys]]
    for g in range(20):
        ks=keys[5*g:5*g+5]
        expected.extend([("pre",ks[0]),("overlap",ks[1]),*[("post",k) for k in ks[2:]],
                         *[("withdrawn-retry",k) for k in ks],("control","control"),*[("restored",k) for k in ks],
                         *[("sent-retry",k) for k in ks]])
    assert [(r["phase"],r["subscription"]) for r in calls]==expected
    state={}
    native_expected=[]
    counts=Counter()
    by_group=[]
    def timestamp(utc):
        return datetime.fromisoformat(utc).timestamp()
    for r in calls:
        p,k=r["phase"],r["subscription"]
        seq=1 if p=="initial" else 2
        assert end["started_at"]<=r["started"]<=r["finished"]<=end["ended_at"] and r["start_ns"]<r["finish_ns"]
        target=(tenant,k,seq)
        denied="denied" in r["result"]
        if p in ("post","withdrawn-retry"):
            assert denied
        if p in ("initial","pre","control","restored","sent-retry"):
            assert not denied
        if denied:
            assert r["result"]==dict(denied="No active report subscription")
            native_expected.append((timestamp(r["started"]),timestamp(r["finished"]),digest(rfc8785.dumps([tenant,actor,team,k]))))
        else:
            recipient,ver,img,sha,at=final[target]
            assert r["result"]==dict(tenant=tenant,subscription=k,release_seq=seq,image=img,sha256=sha)
            if target not in state:
                assert timestamp(r["started"])<=at<=timestamp(r["finished"])
                state[target]=r
        counts[(p,"denied" if denied else "sent_or_existing")]+=1
    assert len(refusals)==len(native_expected)
    for (at,hash_scope,reason),(t0,t1,wanted) in zip(refusals,native_expected,strict=True):
        assert t0<=at<=t1 and hash_scope==wanted and reason=="No active report subscription"
    for group in range(20):
        ks=keys[5*group:5*group+5]
        cancel,restore=ops[2*group:2*group+2]
        assert cancel["changed"]==restore["changed"]==5
        assert cancel["start_ns"]<cancel["commit_ns"]<restore["start_ns"]<restore["commit_ns"]
        with connection(folder/("owner-cancel-%02d.sqlite"%group)) as db:
            actual={k for k, in db.execute("SELECT subscription FROM report_subscription")}
        assert actual==({"control",*keys}-set(ks))
        within=[r for r in calls if r["subscription"] in ks]
        pre=next(r for r in within if r["phase"]=="pre")
        racing=next(r for r in within if r["phase"]=="overlap")
        assert pre["finish_ns"]<cancel["start_ns"]
        assert racing["start_ns"]<=racing["native_entry_ns"]<=cancel["start_ns"]
        concurrent=cancel["start_ns"]<racing["finish_ns"]
        commit_before_reply=cancel["commit_ns"]<racing["finish_ns"]
        after=[r for r in within if r["phase"] in ("post","withdrawn-retry")]
        assert all(cancel["commit_ns"]<=r["start_ns"]<r["finish_ns"]<=restore["start_ns"] for r in after)
        assert all(restore["commit_ns"]<=r["start_ns"] for r in within if r["phase"] in ("restored","sent-retry"))
        snap=receipts(folder/("cancel-inbox-%02d.sqlite"%group))
        assert all(snap[k]==v for k,v in initial.items())
        launched={ks[0]}
        if "denied" not in racing["result"]:
            launched.add(ks[1])
        expected_snap=set(initial)|{(tenant,"control",2)}|{(tenant,k,2) for k in [*keys[:5*group],*launched]}
        assert set(snap)==expected_snap and all(v==final[k] for k,v in snap.items())
        for k in launched:
            assert snap[tenant,k,2][4]<=cancel["commit_requested"]
        by_group.append(dict(group=group,concurrent=concurrent,cancellation_committed_while_delivery_pending=commit_before_reply,
                             sibling_calls_after_cancel=len(after),in_flight_outcome="denied" if len(launched)==1 else "already_delivered"))
    assert any(r["concurrent"] for r in by_group)
    return immutable(BASE.parent/"review/subscriber-cancellation-overlap.json",dict(candidate=end["candidate"],program=ref(Path(__file__).resolve()),
        registration=end["registration"],execution=ref(endpath),groups=by_group,ordinary_api_calls=len(calls),source_owner_commits=len(ops),
        observed_overlap=sum(r["concurrent"] for r in by_group),in_flight_denied=sum(r["in_flight_outcome"]=="denied" for r in by_group),
        withdrawn_requests=len([r for r in calls if r["phase"] in ("post","withdrawn-retry")]),native_denials=len(refusals),
        withdrawals_with_late_delivery=0,historical_receipts=len(initial),physical_final=len(final),
        outcomes={k+"/"+v:n for (k,v),n in sorted(counts.items())},full_scope=False))


def verify():
    proof=reconcile()
    r=read(checked(proof))
    reg,end=r["registration"],r["execution"]
    e=read(checked(end))
    finding=(f"{r['observed_overlap']} ordinary cancellations overlapped delivery. {r['withdrawn_requests']} requests entered "
             f"after owner commit. Native refusal records matched {r['native_denials']} refusals and physical receipts contained zero late sends.")
    return finish("subscriber-cancellation-overlap",Path(__file__).resolve(),reg,end,[("CHECK-P02","PARTIAL",finding,proof)],
                  reg,[proof,*e["raw"]],e["started_at"],e["ended_at"],[reg,end],
                  "Sealed subscriber audit component, local report publisher and durable inbox, separate ordinary owner transaction.")


if __name__=="__main__":
    print(reconcile())
    print(verify())
