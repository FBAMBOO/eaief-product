"""Two real workers, retry injection at both sides of commit, durable wait across server restart."""
import asyncio
from contextlib import asynccontextmanager, closing
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.worker import Worker
from temporalio.exceptions import ApplicationError
from common import args,jsonl,pct,port,save

SOURCE=None

@activity.defn
async def safe_effect(work:dict)->str:
    attempt=activity.info().attempt
    intent=work["intent"]
    with closing(sqlite3.connect(SOURCE)) as db, db:
        db.execute("INSERT INTO calls VALUES (?,?,?)",(intent,attempt,work["fault"]))
    if attempt==1 and work["fault"]=="before":
        raise ApplicationError("simulation: interrupted before commit")
    # Independent source stores the effect and its receipt atomically; retry queries it first.
    with closing(sqlite3.connect(SOURCE)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior=db.execute("SELECT observed FROM effects WHERE intent=?",(intent,)).fetchone()
        if prior is None:
            db.execute("INSERT INTO effects VALUES (?,3)",(intent,))
        elif prior!=(3,):
            return "effect_mismatch"
    if attempt==1 and work["fault"]=="after":
        raise ApplicationError("simulation: reply lost after durable source commit")
    with closing(sqlite3.connect(SOURCE)) as db:
        return "verified" if db.execute("SELECT observed FROM effects WHERE intent=?",(intent,)).fetchone()==(3,) else "unknown_effect"

@workflow.defn(sandboxed=False)
class Controlled:
    def __init__(self):
        self.continue_granted=False
    @workflow.signal
    def release(self):
        self.continue_granted=True
    @workflow.run
    async def run(self,work:dict)->str:
        if work.get("wait"):
            await workflow.wait_condition(lambda:self.continue_granted)
        return await workflow.execute_activity(safe_effect,work,start_to_close_timeout=timedelta(seconds=5),
            retry_policy=RetryPolicy(initial_interval=timedelta(milliseconds=50),maximum_attempts=2))

@asynccontextmanager
async def server(cfg,tmp,address):
    with (cfg.out/"temporal-server.log").open("ab") as log:
        child=subprocess.Popen([str(cfg.bins/"temporal.exe"),"server","start-dev","--ip","127.0.0.1",
            "--port",str(address),"--headless","--ui-disable-news-fetch","--db-filename",str(tmp/"history.db"),
            "--dynamic-config-value","system.enableUpdateWorkflowExecution=true"],
            env=os.environ|{"TEMPORAL_CLI_CONFIG_FILE":str(tmp/"no-user-config.toml"),
                            "TEMPORAL_CLI_SHOW_STACKS":"0"},stdout=log,stderr=log)
        try:
            deadline=time.monotonic()+50
            while True:
                if child.poll() is not None: raise RuntimeError("temporal service exited; see log")
                try:
                    client=await Client.connect(f"127.0.0.1:{address}")
                    if await client.service_client.check_health():
                        break
                except (RuntimeError,OSError):
                    pass
                if time.monotonic()>deadline: raise TimeoutError("Temporal startup")
                await asyncio.sleep(.15)
            yield client
        finally:
            child.terminate()
            child.wait(15)

async def main(cfg):
    global SOURCE
    addr=port()
    raw=[]
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        SOURCE=tmp/"source.db"
        with closing(sqlite3.connect(SOURCE)) as db,db:
            db.execute("CREATE TABLE effects(intent PRIMARY KEY, observed INT)")
            db.execute("CREATE TABLE calls(intent,attempt,cut)")
        def worker(client):
            return Worker(client,task_queue="f2-lab",workflows=[Controlled],activities=[safe_effect])
        async with server(cfg,tmp,addr) as client:
            async with Worker(client,task_queue="f2-lab",workflows=[Controlled]), Worker(
                    client,task_queue="f2-lab",activities=[safe_effect]):
                async def trial(fault,i):
                    intent=fault+"-"+str(i)
                    t=time.perf_counter_ns()
                    h=await client.start_workflow(Controlled.run,{"intent":intent,"fault":fault},
                        id=intent,task_queue="f2-lab",execution_timeout=timedelta(minutes=2))
                    result=await h.result()
                    ms=(time.perf_counter_ns()-t)/1e6
                    history=json.loads((await h.fetch_history()).to_json())
                    with closing(sqlite3.connect(SOURCE)) as db:
                        calls=list(db.execute("SELECT attempt,cut FROM calls WHERE intent=? ORDER BY attempt",(intent,)))
                        effects=list(db.execute("SELECT intent,observed FROM effects WHERE intent=?",(intent,)))
                    raw.append(dict(intent=intent,outcome=result,ms=ms,history=history,calls=calls,effects=effects))
                for batch in range(0,30,10):
                    await asyncio.gather(*(trial(cut,i) for cut in ("before","after") for i in range(batch,batch+10)))
                waiting=await client.start_workflow(Controlled.run,{"intent":"recovery","wait":True,"fault":"none"},
                    id="wait-across-restart",task_queue="f2-lab",execution_timeout=timedelta(minutes=3))
                # A completed workflow task proves the workflow reached its durable wait.
                for _ in range(100):
                    hist=json.loads((await waiting.fetch_history()).to_json())
                    if any("workflowTaskCompletedEventAttributes" in ev for ev in hist["events"]):
                        break
                    await asyncio.sleep(.05)
                else: raise TimeoutError("durable wait was not observed")
                save(cfg.out/"temporal-wait-before.json",hist)
        t=time.perf_counter_ns()
        async with server(cfg,tmp,addr) as client:
            async with worker(client):
                h=client.get_workflow_handle("wait-across-restart")
                await h.signal(Controlled.release)
                restored=await h.result()
                save(cfg.out/"temporal-wait-after.json",json.loads((await h.fetch_history()).to_json()))
                ms=(time.perf_counter_ns()-t)/1e6
        with closing(sqlite3.connect(SOURCE)) as db:
            n=db.execute("SELECT count(*) FROM effects WHERE intent='recovery' AND observed=3").fetchone()[0]
        jsonl(cfg.out/"temporal-histories.jsonl",sorted(raw,key=lambda x:x["intent"]))
        summary={"trials":len(raw),"failed":sum(r["outcome"]!="verified" or r["effects"]!=[(r["intent"],3)] or
                  [a for a,_ in r["calls"]]!=[1,2] for r in raw),"roundtrip_p95_ms":pct([r["ms"] for r in raw]),
                "server_kill_restart_workflow_result":restored,"restart_to_observed_ms":ms,"restored_source_count":n}
        save(cfg.out/"temporal-metrics.json",summary)
        assert summary["failed"]==0 and restored=="verified" and n==1

if __name__=="__main__":
    asyncio.run(main(args()))
