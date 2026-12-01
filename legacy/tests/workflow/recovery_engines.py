"""Compare the same two-step product workload under direct dispatch and a durable Temporal wait."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.worker import Worker

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.budget import BudgetLedger

CONFIG=None
PROMPT="Run the nominated local marker once after the approved fixture signal."
IDENTITY={"task_id":"case","task_revision":7,"step_id":"one","plan_sha256":"f"*64}


def pin(path): return sha256(path.read_bytes()).hexdigest()


def stage(mode,phase):
    inputs,pg,out=CONFIG
    home=out/mode
    state=home/"ledger.sqlite"
    source=home/"verified-receipts.sqlite"
    now=[10]
    ledger=BudgetLedger(state,source,clock=lambda:now[0])
    def query(sql,*args):
        with closing(sqlite3.connect(state.as_uri()+"?mode=ro",uri=True)) as reader:
            return reader.execute(sql,args).fetchall()
    def revision():return query("SELECT revision FROM steps WHERE id='one'")[0][0]
    if phase=="start":
        home.mkdir()
        with closing(sqlite3.connect(source)) as fixture,fixture:
            fixture.execute("CREATE TABLE effects(intent TEXT PRIMARY KEY, step TEXT NOT NULL, fence INTEGER NOT NULL, "
                            "event TEXT NOT NULL, digest TEXT NOT NULL, receipt BLOB NOT NULL)")
        ledger.initialize({"calls":1,"tokens":6})
        ledger.add("one",PROMPT,{"calls":1,"tokens":6},actor="local-reviewer")
        ledger.add("two","Check the result",{"tokens":1},["one"])
        return {"early_child":ledger.unblock("two"),"wait":ledger.pause("one",revision(),"continue",30)}
    prompt_ref="sha256:"+sha256(PROMPT.encode()).hexdigest()
    accepted=ledger.answer("one",revision(),prompt_ref,"continue","local-reviewer")
    old=ledger.claim("one",revision(),"expired-worker",1)
    now[0]=11
    assert ledger.cancel_or_expire("one")=="blocked" and ledger.unblock("one")
    generation=revision()
    barrier=Barrier(2)
    def claim(number):
        barrier.wait(3)
        return ledger.claim("one",generation,"worker-"+str(number),15)
    with ThreadPoolExecutor(max_workers=2) as pool:fences=list(pool.map(claim,range(2)))
    fence=next(n for n in fences if n)
    worker="worker-"+str(fences.index(fence))
    intent=sha256(rfc8785.dumps(["wf_a",IDENTITY])).hexdigest()
    stale=ledger.start_effect("one","expired-worker",old,intent)
    started=ledger.start_effect("one",worker,fence,intent)
    no_receipt=ledger.reconcile("one")
    # The ordinary short-worker path runs in its own processes against an isolated PostgreSQL
    # cluster and real receiver, including a process exit after the signed receipt commits.
    child=subprocess.run([sys.executable,"-I","-B",ROOT/"tests/workflow/short_worker.py",inputs,pg,home/"postgres"],
                         capture_output=True,timeout=100)
    (home/"worker-output.log").write_bytes(child.stdout+child.stderr)
    child.check_returncode()
    run=home/"postgres"
    actual=json.loads((run/"checkpoint-chain.json").read_bytes())
    manifest=json.loads((run/"manifest.json").read_bytes())
    submit=next(row for row in actual if row[3]["command"]=="submit")
    checkpoint=submit[2]
    assert submit[1]==checkpoint["submitted_event"] and submit[3]["checkpoint"]==checkpoint
    assert (checkpoint["operation_key"],checkpoint["step_id"],checkpoint["fence"])==(intent,"one",fence)
    raw_store=run/"independent-effects.sqlite"
    with closing(sqlite3.connect(raw_store.as_uri()+"?mode=ro",uri=True)) as reader:
        [(tenant,event,digest,receipt)]=reader.execute("SELECT tenant,event,digest,receipt FROM effects").fetchall()
    assert tenant=="wf_a" and event==submit[1] and digest==sha256(rfc8785.dumps({"source":"source","marker":submit[3]})).hexdigest()
    proof=rfc8785.dumps({"tenant":tenant,"event_id":event,"digest":digest})
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(manifest["public_receipt_key"])).verify(receipt,proof)
    # The read-back table is populated only from the source receipt and its exact submitted checkpoint.
    with closing(sqlite3.connect(source)) as readback,readback:
        readback.execute("INSERT INTO effects VALUES(?,?,?,?,?,?)",(checkpoint["operation_key"],checkpoint["step_id"],
                         checkpoint["fence"],event,digest,receipt))
    settled=BudgetLedger(state,source,clock=lambda:12).reconcile("one")
    child_ready=ledger.unblock("two")
    child_revision=query("SELECT revision FROM steps WHERE id='two'")[0][0]
    result=dict(answer=accepted,winners=sum(i is not None for i in fences),fence=fence,stale=stale,started=started,
                before_receipt=no_receipt,after_receipt=settled,child_ready=child_ready,
                over_budget=ledger.claim("two",child_revision,"worker",4),quota=query("SELECT unit,held,spent FROM accounts ORDER BY unit"),
                source_effects=1,terminal=actual[-1][2]["operation"],uncertain_history=any(r[2]["operation"]=="unknown_effect" for r in actual),
                actual_crash=any(r["case"]=="deliver after-sink" and r["actual"]==52 for r in json.loads((run/"checks.json").read_bytes())))
    return result


@activity.defn
async def run_stage(phase:str)->dict:
    return await asyncio.to_thread(stage,"temporal",phase)


@workflow.defn(sandboxed=False)
class BoundedWait:
    def __init__(self):self.released=False
    @workflow.signal
    def release(self):self.released=True
    @workflow.run
    async def run(self)->dict:
        opts=dict(start_to_close_timeout=timedelta(seconds=110),retry_policy=RetryPolicy(maximum_attempts=1))
        start=await workflow.execute_activity(run_stage,"start",**opts)
        await workflow.wait_condition(lambda:self.released)
        finish=await workflow.execute_activity(run_stage,"finish",**opts)
        return {"start":start,"finish":finish}


async def compare(inputs,engine_home,pg,out):
    global CONFIG
    CONFIG=(inputs,pg,out)
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from temporal_trial import server
    from common import port
    assert pin(engine_home/"bins/temporal.exe")=="7217238f461165708632307548a1439897ed5f83defc636461bf5d62b31e0f68"
    out.mkdir(parents=True,exist_ok=False)
    async def direct():
        return {p:await asyncio.to_thread(stage,"direct",p) for p in ("start","finish")}
    async def temporal():
        with TemporaryDirectory(prefix="eaief-product-W03-") as tmp:
            async with server(SimpleNamespace(out=out,bins=engine_home/"bins"),Path(tmp),port()) as client:
                async with Worker(client,task_queue="eaief-project-budget",workflows=[BoundedWait],activities=[run_stage]):
                    h=await client.start_workflow(BoundedWait.run,id="same-budget-and-marker",task_queue="eaief-project-budget",
                                                  execution_timeout=timedelta(seconds=150))
                    for _ in range(300):
                        history=await h.fetch_history()
                        if any("activityTaskCompletedEventAttributes" in e for e in json.loads(history.to_json())["events"]):break
                        await asyncio.sleep(.1)
                    else:raise TimeoutError("Workflow did not enter its durable wait")
                    await h.signal(BoundedWait.release)
                    result=await h.result()
                    (out/"history.json").write_text((await h.fetch_history()).to_json(),encoding="utf8")
                    return result
    started=perf_counter()
    arms=await asyncio.gather(direct(),temporal())
    arms=json.loads(json.dumps(arms))
    oracle={"start":{"early_child":False,"wait":True},"finish":dict(answer=True,winners=1,fence=2,stale=False,started=True,
        before_receipt="reconciling",after_receipt="completed",child_ready=True,over_budget=None,quota=[["calls",0,1],["tokens",0,6]],
        source_effects=1,terminal="verified",uncertain_history=True,actual_crash=True)}
    summary=dict(expected=oracle,direct=arms[0],temporal=arms[1],wall_seconds=perf_counter()-started)
    (out/"comparison.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf8")
    assert all(a==oracle for a in arms)


def run(inputs,engine_home,pg,out):
    # The frozen disturbance corpus uses separate dev servers and compares 240 paired runs.
    raw=out/"frozen-pairs"
    if not raw.exists():
        subprocess.run([sys.executable,"-I","-B",ROOT/"experiments/W03/engines.py",inputs,engine_home,raw],check=True)
    details=json.loads((raw/"manifest.json").read_bytes())
    assert all(pin(raw/name)==v for name,v in details["evidence"].items())
    assert details["paired"]["paired_state_and_safety"] and details["paired"]["pairs"]==240 and details["wait"]["failed"]==0
    asyncio.run(compare(inputs,engine_home,pg,out/"product-comparison"))
    card=next(c for c in json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"]=="W03-T03")
    sources=[Path(__file__),ROOT/"experiments/W03/engines.py",ROOT/"tests/workflow/short_worker.py"]
    sources.extend(p for folder in ("budget","workflow","audit","storage") for p in (ROOT/"src/eaief"/folder).iterdir() if p.is_file())
    evidence={p.relative_to(out).as_posix():pin(p) for p in out.rglob("*") if p.is_file()}
    m=dict(node_id="W03-T03",producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
        approved_scope_subject="295ebdf192e3c7de5c7e3d3f3e98593a93694b45466bd2dd1a17bf426889f43e",
        scope="Local direct PostgreSQL short-marker workflow and a bounded Temporal dev-server wait driving the same product budget, dependency and independently signed source receipt.",
        matrix={"short":"Direct worker for validated, bounded marker jobs","long_wait":"Durable Temporal signal and history were verified at the local single-node topology; remote deployment, outage SLA and paid operation remain pending their respective permissions."},
        inputs={k:pin(inputs/k) for k in card["inputs"]},sources={p.relative_to(ROOT).as_posix():pin(p) for p in sources},
        evidence=evidence,pairs=240,physical_crashes=480,wait_trials=details["wait"]["trials"],
        short_worker_checks_per_arm=46,matched_product_arms=2,replay="tests/workflow/recovery_engines.py <verified> <engine home> <pg bin> <fresh output>")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n",encoding="utf8")
    print("240 pairs",m["wait_trials"],"wait trials, two matched full product arms",pin(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
