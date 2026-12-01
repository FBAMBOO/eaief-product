"""Independently reconcile 033 receipts, component scope and its two actual execution windows."""
from datetime import datetime
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rfc8785
from verify_system_observed import connection,finish
from verify_system_reuse import OUT,ROOT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable
from verify_system_subscriber_policy_031 import latency,PHASES
from verify_system_subscription_withdrawal_031 import receipts

BASE=OUT.parent/"remediation-033"
AREA=BASE/"subscriber"
PRIMARY=AREA/"attempt-001"
PATCH=AREA/"restart-correction/attempt-001"


def open_run(folder):
    e=read(folder/"end.json")
    s=read(checked(e["registration"]))
    assert e["candidate"]==s["candidate"]==ref(OUT.parent/"release-033/candidate/EAIEF-REF.zip")
    assert s["registered_at"]<=e["started_at"]<=e["ended_at"]
    for p in [s["driver"],*e["raw"]]:
        checked(p)
    return e,s


def compare(s):
    observations=read(PRIMARY/"imports.json")
    previous=checked(s["component_package"])
    required=("adapters/engineering/__init__.py","adapters/engineering/verify.py","adapters/engineering/build.py",
              "adapters/engineering/policy.sql","adapters/engineering/subscription.sql","src/eaief/planning/__init__.py")
    with ZipFile(previous) as prior,ZipFile(checked(s["candidate"])) as now:
        a,b=[json.loads(z.read("inventory.json")) for z in (prior,now)]
        assert a.keys()==b.keys() and set(now.namelist())==set(b)|{"inventory.json"}
        for z,index in ((now,b),(prior,a)):
            assert all(digest(z.read(name))==h for name,h in index.items())
        changes={k for k in a if prior.read(k)!=now.read(k)}
        expected={"integrations/20261130/context-inspector/development-components.json","integrations/20261130/context-inspector/workspace.py","src/eaief/context/choices.py"}
        assert changes==expected and all(k in a and k not in changes for k in required)
        packaged={};external={}
        for k,h in observations["loaded"].items():
            if k in b:
                assert b[k]==h
                packaged[k]=dict(current=h,component=a[k],equal=h==a[k])
            else:
                assert ref(ROOT/k)["sha256"]==h
                external[k]=h
        assert {"adapters/engineering/__init__.py","src/eaief/planning/__init__.py"}.issubset(packaged)
        invoked=observations["choice_module_python_calls"]
        equal_runtime=all(v["equal"] or k=="src/eaief/context/choices.py" for k,v in packaged.items())
        assert equal_runtime
        eligible=not (set(invoked)-{"<module>"})
        return dict(parent=ref(previous),member_count=len(b),changed={k:dict(before=a[k],after=b[k]) for k in sorted(changes)},
                    required_members={k:b[k] for k in required},loaded=packaged,external_test_imports=external,choice_calls=invoked,
                    reuse_eligibility=eligible,component_overlap=s["parent_evidence"]["subscriber-cancellation-overlap"] if eligible else None,
                    scope="Prior concurrency evidence applies to byte-identical subscriber, plan, persistence and cancellation logic only. Historical timing and concurrency counts stay on the component package. 033 ordinary and recovery results use fresh native receipts.")


def ordinary():
    e,s=open_run(PRIMARY)
    for p in [s["component_driver"],s["delivery_driver"],s["component_protocol"],s["build"],s["standard"],*s["parent_evidence"].values()]:
        checked(p)
    [run]=[r for r in e["runs"] if r["name"]=="api"]
    assert run["code"]==0 and e["code"]==1 and next(r["code"] for r in e["runs"] if r["name"]=="restart")!=0
    coverage=compare(s)
    keys=s["subscriptions"]
    assert len(set(keys))==len(keys)==100
    requests=[json.loads(r) for r in (PRIMARY/"requests.jsonl").read_bytes().splitlines()]
    traced=[json.loads(r) for r in (PRIMARY/"policy-events.jsonl").read_bytes().splitlines()]
    assert len(requests)==len(traced)==404
    historical={};denials=[];phases={}
    verified=read(PRIMARY/"verified.json")
    assert verified["status"]=="pass"
    for i,phase in enumerate(PHASES):
        folder=PRIMARY/phase
        with connection(folder/"policy.sqlite") as db:
            grants={k for k, in db.execute("SELECT subscription FROM report_subscription")}
            [(tenant,actor,team)]=list(db.execute("SELECT tenant,actor,team FROM team_access WHERE method='read'"))
        assert grants==({"control"} if i==1 else {"control",*keys})
        with connection(folder/"publisher.sqlite") as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            fields=[r[1] for r in db.execute("PRAGMA table_info(subscription_denial)")]
            assert fields==["seq","occurred_at","scope_sha256","reason"]
            journal=list(db.execute("SELECT seq,occurred_at,scope_sha256,reason FROM subscription_denial ORDER BY seq"))
            sender={(t,k,n):(to,img,sha) for t,k,n,to,img,sha in db.execute("SELECT * FROM sent_subscription")}
        saved=receipts(folder/"batch.sqlite")|receipts(folder/"control.sqlite")
        expected={(tenant,k,1) for k in ["control",*keys]}
        if i>=1:expected.add((tenant,"control",2))
        if i>=2:expected.update((tenant,k,2) for k in keys)
        assert set(saved)==set(sender)==expected and all(saved[k]==v for k,v in historical.items())
        for k,(recipient,v,img,h,at) in saved.items():
            assert sender[k]==(recipient,img,h) and v=="v"+str(k[2]) and verified["outputs"][v+"/A"]["sha256"]==h
        durations=[];full=[]
        for j,k in enumerate(["control",*keys]):
            r=requests[i*101+j];trace=traced[i*101+j]
            assert (r["phase"],r["subscription"],r["watermark"])==(phase,k,phase[:2])
            assert (trace["subscription"],trace["watermark"])==(k,phase[:2])
            assert run["started_at"]<=r["started"]<=r["finished"]<=run["ended_at"]
            denied=k not in grants
            if denied:
                assert r["response"]==dict(denied="No active report subscription")
                denials.append((datetime.fromisoformat(r["started"]).timestamp(),datetime.fromisoformat(r["finished"]).timestamp(),
                                digest(rfc8785.dumps([tenant,actor,team,k]))))
            else:
                seq=int(phase[1]);to,img,h=sender[tenant,k,seq]
                assert r["response"]==dict(tenant=tenant,subscription=k,release_seq=seq,image=img,sha256=h)
            policy=sum(latency(trace,s["source"]["markers"],denied,True).values())
            assert 0<policy<=r["elapsed_ns"]
            if k!="control":
                durations.append(policy);full.append(r["elapsed_ns"])
        assert len(journal)==len(denials)
        for j,((seq,at,scope,reason),(start,end,wanted)) in enumerate(zip(journal,denials,strict=True),1):
            assert seq==j and start<=at<=end and scope==wanted and reason=="No active report subscription"
        historical=saved
        p95=sorted(durations)[94]
        phases[phase]=dict(native_rows=len(journal),batch_n=100,policy_p95_ms=p95/1e6,full_p95_ms=sorted(full)[94]/1e6,
                           local_policy_threshold_met=p95<=s["latency_rule"]["max_ns"])
    return immutable(BASE/"review/subscriber-ordinary.json",dict(program=ref(Path(__file__).resolve()),candidate=e["candidate"],
        registration=e["registration"],execution=ref(PRIMARY/"end.json"),window=run,calls=len(requests),native_denials=len(denials),
        after_withdrawal_deliveries=0,retained_batch_workbooks=100,physical_final=len(historical),phases=phases,scope_check=coverage))


def restart():
    e,s=open_run(PATCH)
    assert e["code"]==0
    for p in [s["fixture"],s["restart_driver"],s["failed_subprocess"],s["original"]]:
        checked(p)
    result=read(PATCH/"results/readback.json")
    assert result["candidate_sha256"]==e["candidate"]["sha256"]
    inbox=PATCH/"results/recipient.sqlite"
    assert ref(inbox)["sha256"]==result["receiver_sha256"]
    with connection(inbox) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        rows=list(db.execute("SELECT release_seq,version,content_sha256,workbook,recipient,subscription FROM report_delivery ORDER BY release_seq"))
    evidence=[]
    for seq,v,h,body,to,k in rows:
        assert body[:4]==b"PK\x03\x04" and digest(body)==h and (to,k)==("crash-test-recipient","restart")
        evidence.append(dict(seq=seq,version=v,sha256=h))
    assert [r["version"] for r in evidence]==["v1","v2"]
    a,b=result["events"]
    assert a["interrupted"]["exit"]==73 and a["interrupted"]["fault"]=="precommit" and a["before"]==a["after"]==[] and a["retried"]==evidence[:1]
    assert b["interrupted"]["exit"]==74 and b["interrupted"]["fault"]=="lost_reply" and b["before"]==evidence[:1] and b["after"]==b["retried"]==evidence
    return immutable(BASE/"review/subscriber-restart.json",dict(program=ref(Path(__file__).resolve()),candidate=e["candidate"],
        registration=e["registration"],execution=ref(PATCH/"end.json"),initial_harness_failure=s["failed_subprocess"],precommit_visible=0,
        precommit_after_retry=1,committed_before_lost_reply=2,after_lost_reply_retry=2,physical=evidence))


def verify(which):
    if which not in ("api","restart"):
        raise ValueError(which)
    proof=ordinary() if which=="api" else restart()
    result=read(checked(proof));reg,end=result["registration"],result["execution"];e=read(checked(end))
    if which=="api":
        p95=result["phases"]["v2-withdrawn"]["policy_p95_ms"]
        detail=f"404 ordinary 033 requests yielded all 100 native refusal receipts and zero new withdrawn subscriptions. Audited policy P95 was {p95:.4f} ms."
        nodes=[("CHECK-P02","PARTIAL",detail,proof),("W08-T03","PARTIAL","033 signed workbooks were physically delivered through two isolated receivers. Hosted channels remain open.",proof)]
        start,stop=result["window"]["started_at"],result["window"]["ended_at"]
    else:
        nodes=[("W08-T03","PARTIAL","The corrected external restart fixture exercised the sealed 033 sender. It retained zero precommit workbooks, and exactly two committed releases after ordinary retries and a lost reply.",proof)]
        start,stop=e["started_at"],e["ended_at"]
    return finish("subscriber-033-"+which,Path(__file__).resolve(),reg,end,nodes,reg,[proof,*e["raw"]],
                  start,stop,[reg,end],"Sealed integrated 033, local publisher, native ReportViewer workbooks and independent receiver databases.")


if __name__=="__main__":
    for fn,mode in [(ordinary,"api"),(restart,"restart")]:
        print(fn())
        print(verify(mode))
