"""Send the same dependent tasks, human signal, lease budget and lost-reply work to both schedulers."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
from leases import Queue
from temporalio import activity,workflow
from temporalio.worker import Worker


BASE=None
PROMPT="sha256:"+hashlib.sha256(b"local matched two-step fixture").hexdigest()


def stage(mode,phase):
    home=BASE/mode
    state=home/"journal.sqlite";source=home/"effects.sqlite"
    q=Queue(state)
    def read(sql,*args):
        with closing(sqlite3.connect(state.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute(sql,args).fetchall()
    if phase=="start":
        home.mkdir()
        q.initialize({"calls":1,"tokens":6})
        q.add("parent",PROMPT,{"calls":1,"tokens":6})
        q.add("dependent",PROMPT,{"tokens":1},["parent"])
        with closing(sqlite3.connect(source)) as c,c:
            c.execute("create table effects(intent primary key,step,fence)")
        return {"denied_early":not q.unblock("dependent"),"wait":q.pause("parent",1,"Q",20)}
    accepted=q.answer("parent",2,PROMPT,"Q","fixture-owner",10)
    gate=Barrier(2)
    def compete(_):
        gate.wait(5);return q.claim("parent",3,11,4)
    with ThreadPoolExecutor(2) as pool:fences=list(pool.map(compete,range(2)))
    fence=next(i for i in fences if i is not None)
    stale=q.start_effect("parent",fence-1,12,"wrong")
    handoff=q.start_effect("parent",fence,12,"idempotent")
    before=Queue(state).reconcile("parent",source)
    worker=subprocess.run([sys.executable,"-I","-B","-c",
        "import sqlite3,sys,os; c=sqlite3.connect(sys.argv[1]); c.execute('insert into effects values(?,?,?)',('idempotent','parent',1)); c.commit(); os._exit(17)",
        str(source)],capture_output=True,timeout=10)
    reopened=Queue(state)
    after=reopened.reconcile("parent",source)
    new_ready=reopened.unblock("dependent")
    exhausted=reopened.claim("dependent",2,15,10)
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as conn:
        effects=conn.execute("select * from effects order by 1").fetchall()
    return dict(human=accepted,winners=sum(i is not None for i in fences),stale_fence_admitted=stale,
                intent=handoff,before_source=before,worker_exit=worker.returncode,after_reopen=after,dependent_ready=new_ready,
                exhausted_claim=exhausted,budgets=read("select unit,held,spent from accounts order by unit"),effects=effects)


@activity.defn
async def execute_stage(phase:str)->dict:
    return stage("temporal",phase)


@workflow.defn(sandboxed=False)
class Waiting:
    def __init__(self):self.released=False
    @workflow.signal
    def resume(self):self.released=True
    @workflow.run
    async def run(self)->dict:
        initial=await workflow.execute_activity(execute_stage,"start",start_to_close_timeout=timedelta(seconds=10))
        await workflow.wait_condition(lambda:self.released)
        finish=await workflow.execute_activity(execute_stage,"finish",start_to_close_timeout=timedelta(seconds=20))
        return {"start":initial,"finish":finish}


async def matched(inputs,bin_dir,out):
    global BASE
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from common import port
    from temporal_trial import server
    out.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="eaief-w03-schedulers-") as tmp:
        BASE=Path(tmp)
        states={"db":{p:stage("db",p) for p in ("start","finish")}}
        async with server(SimpleNamespace(out=out,bins=bin_dir),BASE,port()) as client:
            async with Worker(client,task_queue="eaief-fixture",workflows=[Waiting],activities=[execute_stage]):
                h=await client.start_workflow(Waiting.run,id="matched-two-step",task_queue="eaief-fixture",
                                              execution_timeout=timedelta(seconds=50))
                for _ in range(200):
                    history=json.loads((await h.fetch_history()).to_json())
                    if any("activityTaskCompletedEventAttributes" in e for e in history["events"]):break
                    await asyncio.sleep(.05)
                else:raise TimeoutError("did not reach the explicit wait")
                await h.signal(Waiting.resume)
                states["temporal"]=await h.result()
                (out/"history.json").write_text((await h.fetch_history()).to_json(),encoding="utf8")
        # Normalise JSON serialisation of tuples for exact comparison with wire results.
        states=json.loads(json.dumps(states))
        expected={"start":{"denied_early":True,"wait":True},"finish":{"human":True,"winners":1,"stale_fence_admitted":False,
            "intent":True,"before_source":"reconciling","worker_exit":17,"after_reopen":"completed","dependent_ready":True,
            "exhausted_claim":None,"budgets":[["calls",0,1],["tokens",0,6]],"effects":[["idempotent","parent",1]]}}
        passed=all(arm==expected for arm in states.values())
        (out/"comparisons.json").write_text(json.dumps(dict(expected=expected,arms=states,passed=passed),indent=2),encoding="utf8")
        assert passed
        print("2 real schedulers; identical budget, dependency, fence and lost-reply outcomes")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("inputs","bin_dir","out"):p.add_argument(key,type=Path)
    a=p.parse_args()
    asyncio.run(matched(a.inputs.resolve(),a.bin_dir.resolve(),a.out.resolve()))
