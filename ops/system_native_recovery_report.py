"""Account for every current-product job, PostgreSQL checkpoint, independent source row and actual recovery interval."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sqlite3
import sys
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now

def stamp(s):return datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
def p95(data):return sorted(data)[ceil(.95*len(data))-1]
def pin(x):return sha256(rfc8785.dumps(x)).hexdigest()
def lines(f):
    with (gzip.open(f,"rt",encoding="utf8") if f.suffix==".gz" else f.open(encoding="utf8")) as data:
        for line in data:yield json.loads(line)
def peak(intervals):
    events=[(t,add) for begin,end in intervals for t,add in ((begin,1),(end,-1))]
    n=limit=0
    for _,change in sorted(events):n+=change;limit=max(limit,n)
    assert n==0
    return limit

def run(ver,attempt):
    base=BASE/("release-"+ver)/"native-workflow-matrix"/attempt
    plan=read(base/"registration.json");closed=read(base/"execution.json")
    assert closed["outcome"]=="OBSERVED" and closed["registration"]==ref(base/"registration.json")
    expected={f"{arm}-{cut.replace('_','-')}-{n}" for arm in plan["arms"] for cut in plan["cuts"] for n in range(plan["repeats"])}
    events=list(lines(base/"raw-events.jsonl"));by_task={(r["task"],r["phase"]):r for r in events}
    finished=list(lines(base/"completion.jsonl"));assert len(events)==len(by_task)==2*len(expected) and len(finished)==len(expected)==len({r["task"] for r in finished})
    chains=defaultdict(list);audited=0
    for task,index,command,event,st,mark,md,outcome,od,receipt in lines(base/"checkpoints.jsonl.gz"):
        assert task in expected and index==len(chains[task])+1==st["revision"] and mark==dict(event="short_workflow",command=command,checkpoint=st)
        assert event=="short-"+pin(["wf_a",task,command]) and md==od==pin(dict(source="source",marker=mark)) and st["spent"] in (0,1)
        if chains[task]:assert chains[task][-1][0]["spent"]<=st["spent"]
        chains[task].append((st,md,outcome,receipt));audited+=1
    assert chains.keys()==expected
    source=base/"source.sqlite"
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        receipts={e:(t,d,s) for t,e,d,s in db.execute("SELECT tenant,event,digest,receipt FROM effects")}
    public=Ed25519PublicKey.from_public_bytes(bytes.fromhex(plan["public_receipt_key"]))
    windows=defaultdict(list);time_by=defaultdict(list);totals=Counter()
    for job in finished:
        task,arm=job["task"],job["arm"];pre=by_task[task,"cut"];post=by_task[task,"resume"]
        assert task in expected and pre["exit"]==70 and post["exit"]==0 and pre["pid"]!=post["pid"]
        before=pre["observed"];assert [before["state"]["step"],len(before["receipts"])]==plan["cut_expected"][job["cut"]]
        st=post["observed"]["state"];ev=st["submitted_event"];t,d,s=receipts[ev];public.verify(s,rfc8785.dumps(dict(tenant=t,event_id=ev,digest=d)))
        pay,=[r for r in chains[task] if r[0]["step"]=="running" and r[0]["operation"]=="submitted" and r[2]=="acknowledged" and r[3]==s.hex()]
        assert pay[1]==d and chains[task][-1][0]==st and st["operation"]=="verified" and st["spent"]==1
        assert post["worker"]["old_fence_accepted"] is False
        times=(stamp(job["started"]),stamp(job["ended"]));windows[arm].append(times)
        recovery=stamp(post["ended"])-stamp(pre["ended"]);assert 0<=recovery<=plan["window_sla_s"]
        time_by[arm].append((recovery,job["wall_seconds"]))
        if arm=="temporal":
            hist=list(json.loads(gzip.decompress((base/"histories"/(task+".json.gz")).read_bytes()))["events"])
            codes=[v["eventType"] for v in hist]
            assert codes.count("EVENT_TYPE_ACTIVITY_TASK_COMPLETED")==2 and codes[-1]=="EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED"
        totals[arm]+=1
    assert len(receipts)==len(expected)
    with closing(sqlite3.connect((base/"dispatch.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        queue=dict(db.execute("SELECT task,stage FROM jobs"))
    assert queue=={task:4 for task in expected if task.startswith("db-")}
    summary={arm:dict(jobs=totals[arm],rto_p95_s=p95([v[0] for v in time_by[arm]]),rto_max_s=max(v[0] for v in time_by[arm]),
        full_job_p95_s=p95([v[1] for v in time_by[arm]]),peak_admitted_jobs=peak(windows[arm])) for arm in plan["arms"]}
    save(base/"accounting.json",dict(candidate=plan["candidate"],registration=ref(base/"registration.json"),execution=ref(base/"execution.json"),observer=ref(Path(__file__).resolve()),
        at=now(),jobs=len(expected),pairs=len(expected)//2,process_exits=len(expected),confirmed_source_effects=len(receipts),audited_revisions=audited,
        stale_submissions_accepted=0,over_budget=0,false_success=0,unresolved_jobs=0,db_jobs_initially_queued=len(queue),db_jobs_still_queued=0,
        event_population="Only the submitted business marker has an independently signed receiver effect. Every other state also has its own transactional audit intent.",
        qualification="The two arms share the same product short-workflow calls in separate processes and stores per logical task. The separately registered long-wait experiment covers signalling and server restart. External topology remains distinct.",by_arm=summary))
    print(summary)


if __name__=="__main__":run(*sys.argv[1:])

