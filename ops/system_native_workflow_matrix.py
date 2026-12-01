"""Compare current product SQL commits and independent durable receiver effects across matching DB and Temporal jobs."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timedelta,timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from threading import Lock
from time import perf_counter,perf_counter_ns
from types import SimpleNamespace
from temporalio import activity,workflow
from temporalio.common import RetryPolicy
from temporalio.worker import Worker
import rfc8785
from psycopg import sql
from psycopg.types.json import Jsonb
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,now,save
from system_trace_release import paths,SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

SELF=Path(__file__).resolve();CHILD=SELF.with_name("system_native_workflow_worker.py")
CUTS=("before_running","after_running","before_source_commit","after_source_commit","before_validating","after_validating","before_completed","after_completed")
ORACLE=dict(zip(CUTS,[("ready",0),("running",0),("running",0),("running",1),("running",1),("validating",1),("validating",1),("completed",1)]))
STATE={}
LOCK=Lock()

def safe_json(value):return json.dumps(value,separators=(",",":"),ensure_ascii=False)
def log(path,row):
    with LOCK,path.open("a",encoding="utf8") as out:out.write(safe_json(row)+"\n")

def read_checkpoint(task):
    with STATE["connect"]() as db:
        state=db.execute("SELECT state FROM eaief_workflow.checkpoint WHERE tenant=%s AND task_id=%s ORDER BY revision DESC LIMIT 1",("wf_a",task)).fetchone()[0]
    event=state.get("submitted_event");receipts=[]
    if event:
        with closing(sqlite3.connect(STATE["sink"],timeout=30)) as source:
            receipts=source.execute("SELECT tenant,event,digest,hex(receipt) FROM effects WHERE event=?",(event,)).fetchall()
    return dict(state=state,receipts=receipts)

def phase(job,tag):
    arm,cut,k=job;task=f"{arm}-{cut.replace('_','-')}-{k}";folder=STATE["out"]
    queued=time_ns=perf_counter_ns();ready_at=now()
    if arm=="db":
        with closing(sqlite3.connect(STATE["queue"],timeout=30)) as queue,queue:
            expected=0 if tag=="cut" else 2
            assert queue.execute("UPDATE jobs SET stage=? WHERE task=? AND stage=?",(expected+1,task,expected)).rowcount==1
    data=dict(task=task,cut=cut,phase=tag,roles=STATE["roles"],key=STATE["private"],sink=str(STATE["sink"]))
    with subprocess.Popen([SERVICE,"-I","-B","-X","utf8",CHILD,STATE["home"]],cwd=STATE["home"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
        pid=child.pid;body,error=child.communicate(safe_json(data).encode(),timeout=75)
        code=child.returncode
    snap=read_checkpoint(task) if code in (0,70) else None
    record=dict(task=task,arm=arm,cut=cut,repeat=k,phase=tag,pid=pid,exit=code,started=ready_at,ended=now(),elapsed_ms=(perf_counter_ns()-time_ns)/1e6,observed=snap)
    if body:record["worker"]=json.loads(body)
    if error:record["error"]=error.decode("utf8","replace")[-3000:]
    log(folder/"raw-events.jsonl",record)
    expected_code=70 if tag=="cut" else 0
    assert code==expected_code,(task,tag,code,record.get("error"))
    if tag=="cut":
        step,count=ORACLE[cut];assert (snap["state"]["step"],len(snap["receipts"]))==(step,count),(task,snap)
    else:
        assert snap["state"]["operation"]=="verified" and snap["state"]["spent"]==1 and len(snap["receipts"])==1 and record["worker"]["old_fence_accepted"] is False
        t,event,digest,signature=snap["receipts"][0]
        STATE["public"].verify(bytes.fromhex(signature),rfc8785.dumps(dict(tenant=t,event_id=event,digest=digest)))
    if arm=="db":
        with closing(sqlite3.connect(STATE["queue"],timeout=30)) as queue,queue:
            expected=1 if tag=="cut" else 3
            assert queue.execute("UPDATE jobs SET stage=? WHERE task=? AND stage=?",(expected+1,task,expected)).rowcount==1
    return dict(task=task,exit=code,pid=pid,step=snap["state"]["step"],effect_count=len(snap["receipts"]))

@activity.defn
def native_phase(args:list)->dict:return phase(tuple(args[:3]),args[3])

@workflow.defn(sandboxed=False)
class NativeRecovery:
    @workflow.run
    async def run(self,job:list)->list:
        outputs=[]
        for tag in ("cut","resume"):
            outputs.append(await workflow.execute_activity(native_phase,[*job,tag],start_to_close_timeout=timedelta(seconds=100),retry_policy=RetryPolicy(maximum_attempts=1)))
        return outputs

async def dispatch(jobs,host,out,engines):
    with ThreadPoolExecutor(6) as pool:
        from common import port
        from temporal_trial import server
        async with server(SimpleNamespace(out=out,bins=engines/"bins"),host,port()) as client:
            async with Worker(client,task_queue="eaief-native-recovery",workflows=[NativeRecovery], activities=[native_phase],activity_executor=pool,max_concurrent_activities=6):
                def direct(job):
                    return [phase(job,tag) for tag in ("cut","resume")]
                async def execute(job):
                    arm,cut,ix=job;task=f"{arm}-{cut.replace('_','-')}-{ix}";begin=now();t=perf_counter()
                    if arm=="db":
                        rows=await asyncio.get_running_loop().run_in_executor(pool,direct,job)
                    else:
                        handle=await client.start_workflow(NativeRecovery.run,list(job),id=task,task_queue="eaief-native-recovery",execution_timeout=timedelta(minutes=5))
                        rows=await handle.result()
                        history=json.loads((await handle.fetch_history()).to_json())
                        with gzip.open(out/"histories"/(task+".json.gz"),"wb",compresslevel=3) as f:f.write(safe_json(history).encode())
                    assert rows[0]["pid"]!=rows[1]["pid"]
                    elapsed=perf_counter()-t
                    log(out/"completion.jsonl",dict(task=task,arm=arm,cut=cut,repeat=ix,started=begin,ended=now(),wall_seconds=elapsed,phases=rows))
                for i in range(0,len(jobs),6):await asyncio.gather(*(execute(job) for job in jobs[i:i+6]))

def run(ver,attempt,repeats):
    assert repeats in (1,30)
    base,pkg=paths(ver);candidate=ref(pkg);lp=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/lp["path"]);node="W03-T03"
    scope=ledger["nodes"]["S-SCOPE-"+node];assert ledger["reference_candidate"]==candidate and scope["state"]=="AUTO_ADMITTED" and not ledger["nodes"][node]["waiting_on"]
    out=base/"native-workflow-matrix"/attempt;out.mkdir(parents=True);(out/"histories").mkdir();temp=Path(gettempdir()).resolve();eng=temp/"eaief_f2_service_replay_805036be"
    key=Ed25519PrivateKey.generate();reg=out/"registration.json"
    save(reg,dict(revision="CR-F2-005",candidate=candidate,ledger=lp,scope=scope["receipt"],registered_at=now(),runner=ref(SELF),worker=ref(CHILD),
        public_receipt_key=key.public_key().public_bytes_raw().hex(),repeats=repeats,cuts=CUTS,cut_expected=ORACLE,arms=["db","temporal"],window_sla_s=300,
        population="Each arm and key has its own signed-permit task, real PostgreSQL short workflow and independently signed SQLite business receipt. Every cut exits a real subprocess before or after the real transaction commits. New processes resume on both engines.",
        source_data="One synthetic local marker per key, authorized SIM tenant and local receiver. Shared isolated PostgreSQL instance and indexed scope per task rather than a per-customer deployment."))
    start=now();jobs=[(arm,cut,k) for k in range(repeats) for cut in CUTS for arm in ("db","temporal")]
    succeeded=False;error=None
    try:
        with TemporaryDirectory(prefix="realflow-") as temp_name:
            home=Path(temp_name).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial");inputs=home/".runtime/verified";pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
            sys.path.insert(0,str(inputs/"E1/labs/service/code"));from pg_local import isolated_pg
            os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
            sink=out/"source.sqlite";queue=out/"dispatch.sqlite"
            with closing(sqlite3.connect(sink)) as db,db:db.execute("CREATE TABLE effects(tenant,event,digest,receipt,PRIMARY KEY(tenant,event))")
            with closing(sqlite3.connect(queue)) as db,db:
                db.execute("PRAGMA journal_mode=WAL");db.execute("CREATE TABLE jobs(task PRIMARY KEY,stage INTEGER)")
                db.executemany("INSERT INTO jobs VALUES(?,0)",[(f"db-{c.replace('_','-')}-{i}",) for a,c,i in jobs if a=="db"])
            with isolated_pg(pg) as connect,connect() as admin:
                for migration in ("storage/001_tenant_revision.sql","audit/001_transactional_events.sql","workflow/001_short_task.sql"):
                    admin.execute((home/"src/eaief"/migration).read_text("utf8"))
                roles={}
                for label,role,group in (("native","wf_a","eaief_store_client"),("delivery","wf_dispatch","eaief_audit_dispatch")):
                    password=secrets.token_urlsafe(20)
                    admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(sql.Identifier(role),sql.Literal(password),sql.Identifier(group)))
                    roles[label]=[admin.info.port,"postgres",role,password]
                admin.execute("INSERT INTO eaief_store.tenant_source VALUES('wf_a','source',true)");admin.execute("INSERT INTO eaief_audit.worker_tenant VALUES('wf_dispatch','wf_a')")
                for arm,cut,ix in jobs:
                    tid=f"{arm}-{cut.replace('_','-')}-{ix}"
                    gate=dict(task_id=tid,task_revision=7,step_id="one",plan_sha256="f"*64,budget=1,permit=True,dependencies_valid=True,scope="local-short-marker")
                    admin.execute("INSERT INTO eaief_workflow.permit VALUES('wf_a',%s,'source',1,%s)",(tid,Jsonb(gate)))
                STATE.update(home=home,sink=sink,queue=queue,private=key.private_bytes_raw().hex(),public=key.public_key(),roles=roles,connect=connect,out=out)
                try:asyncio.run(dispatch(jobs,home/"temporal",out,eng))
                finally:
                    with gzip.open(out/"checkpoints.jsonl.gz","wt",encoding="utf8",compresslevel=3) as f:
                        for row in admin.execute("SELECT c.task_id,c.revision,c.command_id,c.event_id,c.state,m.body,m.digest,o.state,o.event_digest,o.receipt_signature FROM eaief_workflow.checkpoint c JOIN eaief_audit.marker m USING(tenant,event_id) JOIN eaief_audit.outbox o USING(tenant,event_id) ORDER BY c.task_id,c.revision"):
                            f.write(safe_json(row)+"\n")
                    STATE.clear()
        succeeded=True
    except Exception as exc:error=repr(exc);raise
    finally:save(out/"execution.json",dict(candidate=candidate,registration=ref(reg),started_at=start,ended_at=now(),outcome="OBSERVED" if succeeded else "INCOMPLETE",error=error,
        raw=[ref(f) for f in sorted(out.rglob("*")) if f.is_file() and f!=reg]))


if __name__=="__main__":run(sys.argv[1],sys.argv[2],int(sys.argv[3]))

