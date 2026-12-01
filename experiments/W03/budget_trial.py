"""Exercise dependency, multi-unit lease, cancelled handoff and version-bound human response."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from threading import Barrier
from time import perf_counter

from leases import Queue


def digest(p):return sha256(p.read_bytes()).hexdigest()


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    root=Path(__file__).resolve().parents[2]
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    detail=next(n["detail"] for n in dag["nodes"] if n["id"]=="X-SCOPE-W03-T02")
    patient=out/"source.sqlite"; store=out/"ledger.sqlite"
    with closing(sqlite3.connect(patient)) as db,db:
        db.execute("CREATE TABLE effects(intent PRIMARY KEY, step, fence)")
    q=Queue(store)
    q.initialize({"steps":4,"tokens":10,"external":2})
    def sql(statement,args=(),path=store):
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            return [list(row) for row in db.execute(statement,args)]
    def receipt(intent,key,fence):
        with closing(sqlite3.connect(patient)) as db,db:
            db.execute("INSERT INTO effects VALUES(?,?,?)",(intent,key,fence))
    def revision(key):return sql("SELECT revision FROM steps WHERE id=?",(key,))[0][0]
    checks=[]
    def c(label,expected,actual):
        checks.append(dict(case=label,actual=actual,expected=expected,passed=actual==expected))
    prompts={key:"Inspect the isolated fixture "+key for key in ["one","two","child","human","changed","follow"]}
    def prompt(key):return "sha256:"+sha256(prompts[key].encode()).hexdigest()
    (out/"prompts.json").write_text(json.dumps(prompts,indent=2),encoding="utf8")
    for key in ("one","two"):q.add(key,prompt(key),{"steps":2,"tokens":8,"external":1})
    q.add("child",prompt("child"),{"steps":1,"tokens":1},["one","two"])
    c("dependent-cannot-claim",None,q.claim("child",revision("child"),0,10))
    c("unfinished-dependencies",False,q.unblock("child"))
    start=Barrier(2)
    def compete(key):
        v=revision(key);start.wait(5);return q.claim(key,v,1,5)
    begin=perf_counter()
    with ThreadPoolExecutor(2) as pool:outcomes=list(pool.map(compete,["one","two"]))
    elapsed=perf_counter()-begin
    c("one-last-token-quota",1,outcomes.count(1))
    winner=["one","two"][outcomes.index(1)];loser="two" if winner=="one" else "one"
    c("no-partial-reserves",[["external",1],["steps",2],["tokens",8]],sql("SELECT unit,held FROM accounts ORDER BY unit"))
    c("wrong-fence",False,q.start_effect(winner,78,2,"must-not-send"))
    c("lease-past-end",False,q.start_effect(winner,1,6,"must-not-send"))
    c("lease-expired-rollback","blocked",q.cancel_or_expire(winner,6))
    c("no-leaked-reservation",[],sql("SELECT * FROM reservations"))
    c("recomputed",True,q.unblock(winner))
    v=revision(winner);ready=Barrier(2)
    def acquire_same(_):
        ready.wait(5);return q.claim(winner,v,7,5)
    with ThreadPoolExecutor(2) as pool:reclaims=list(pool.map(acquire_same,range(2)))
    c("two-workers-same-revision",[2],[x for x in reclaims if x is not None])
    c("previous-worker-stale",False,q.start_effect(winner,1,8,"old"))
    c("no-boolean-fence",False,q.start_effect(winner,True,8,"old"))
    c("effect-locked-before-submit",True,q.start_effect(winner,2,8,"intent-locked"))
    c("malformed-cancel-flag",False,q.cancel_or_expire(winner,8,cancel="false"))
    c("cancel-during-submission","reconciling",q.cancel_or_expire(winner,8,cancel=True))
    c("new-process-empty-source-still-unknown","reconciling",Queue(store).reconcile(winner,patient.resolve()))
    c("held-while-unresolved",3,len(sql("SELECT * FROM reservations")))
    c("repeat-submit-once",False,q.start_effect(winner,2,8,"another"))
    receipt("intent-locked",winner,2)
    c("source-proved-actual-effect","completed",q.reconcile(winner,patient.resolve()))
    q.add("follow",prompt("follow"),{"tokens":1},[winner])
    c("verified-prerequisite",True,q.unblock("follow"))
    c("effect-cancel-preserved",[[1,"intent-locked","completed"]],sql("SELECT cancel,intent,state FROM steps WHERE id=?",(winner,)))
    c("durable-cancel-at-effect-boundary",[["reconciling",8]],sql("SELECT phase,requested_at FROM cancel_requests WHERE step=?",(winner,)))
    c("source-count",[[1]],sql("SELECT count(*) FROM effects",path=patient))
    c("settle-idempotent","completed",q.reconcile(winner,patient.resolve()))
    c("no-spent-twice",8,sql("SELECT spent FROM accounts WHERE unit='tokens'")[0][0])
    c("still-cannot-fund-loser",None,q.claim(loser,revision(loser),9,3))
    c("pre-send-cancel","cancelled",q.cancel_or_expire(loser,9,cancel=True))
    c("dependency-cancelled",False,q.unblock("child"))
    q.add("human",prompt("human"),{"steps":1,"tokens":1})
    c("malformed-human-version",False,q.pause("human",True,"question-4",45))
    c("malformed-human-expiry",False,q.pause("human",revision("human"),"question-4","45"))
    c("wait",True,q.pause("human",revision("human"),"question-4",45))
    current=revision("human")
    for label,expected,prompt_key,question,who,clock in [
        ("old-revision",current-1,"human","question-4","fixture-owner",40),
        ("wrong-prompt",current,"changed","question-4","fixture-owner",40),
        ("wrong-question",current,"human","question-5","fixture-owner",40),
        ("wrong-owner",current,"human","question-4","another",40),
        ("expired",current,"human","question-4","fixture-owner",45)]:
        c(label,False,q.answer("human",expected,prompt(prompt_key),question,who,clock))
    original_prompt=prompt("human")
    c("resume-after-reopen",True,Queue(store).answer("human",current,original_prompt,"question-4","fixture-owner",44))
    c("cannot-reuse-answer",False,q.answer("human",current,original_prompt,"question-4","fixture-owner",44))
    c("global-budget-invariants",[],sql("SELECT unit FROM accounts WHERE held<0 OR spent<0 OR capacity<held+spent"))
    c("reservations-reconcile-per-unit",[],sql("SELECT a.unit FROM accounts a WHERE held != "
      "COALESCE((SELECT sum(r.amount) FROM reservations r WHERE r.unit=a.unit),0)"))
    c("outbox-matches-current-revision",[],sql("SELECT s.id FROM steps s WHERE revision!=(SELECT MAX(e.revision) FROM events e WHERE e.step=s.id)"))
    with (out/"observations.jsonl").open("w",encoding="utf8") as f:
        for row in checks:f.write(json.dumps(row)+"\n")
    state={table:sql("SELECT * FROM "+table+" ORDER BY 1") for table in ("steps","accounts","reservations","events","cancel_requests")}
    state["effects"]=sql("SELECT * FROM effects",path=patient)
    (out/"state.json").write_text(json.dumps(state,indent=2),encoding="utf8")
    exclusions="Local synthetic lease store and read-only source receipts, no production identities, billing, distributed quorum or site RTO."
    errors=[r["case"] for r in checks if not r["passed"]]
    m=dict(node_id="X-SCOPE-W03-T02",producer_id="Codex /root/baselines",scope=detail["operation"],requested=detail,
        source={"experiments/W03/"+n:digest(Path(__file__).with_name(n)) for n in ("budget_trial.py","leases.py")},
        frozen={n:digest(inputs/n) for n in detail["inputs"]},reviewed_at=datetime.now(timezone.utc).isoformat(),
        observed_checks=len(checks),failures=errors,race_duration_s=elapsed,independent_readback="SQLite mode=ro using independent connections",
        evidence={p.name:digest(p) for p in out.iterdir()},limitations=exclusions,
        alternative="Compare durable workflow histories with direct source receipts and a transactionally reserved database queue.",
        costs="Isolated Windows host, Python and two local fixture databases; no billable services.",
        rollback="Cancel unsubmitted work and release unspent units. Retain reservations and seek source evidence after a possible send.",
        formal_acceptance=False)
    (out/"manifest.json").write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding="utf8")
    print("W03-T02",len(checks),errors)
    return bool(errors)


if __name__=="__main__":
    raise SystemExit(run(*(Path(p).resolve() for p in sys.argv[1:])))
