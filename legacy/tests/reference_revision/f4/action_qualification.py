"""Qualify one isolated source-atomic transfer, a lost response, and a separately approved compensation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from time import time
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import RUN,QUEUE,atomic,decode,encoded,read,ref,require

OUT=RUN/"admission/w09-action-004"
DB=OUT/"source.sqlite"
CANDIDATE=RUN/"reference-product-004/EAIEF-REF.zip"
ORDER="SO-W09-004"
TENANT="action-qualification-004"
BASE=dict(tenant=TENANT,order=ORDER,requester="w09-requester",policy_epoch=1)
FORWARD=dict(BASE,to_team="DST",expected_revision=7,intent="w09-forward")
REVERSE=dict(BASE,to_team="SRC",expected_revision=8,intent="w09-compensate")
NODE="W09-T03"
PERMIT="S-SCOPE-W09-T03"
OPS=["Native read of source order and effect journal; prepare the exact SRC@7 to DST intent.",
     "Reject forward/compensation requests when no matching approval exists.",
     "Separate controller approval of exact forward and compensation intents.",
     "Four independent native connections submit the same approved forward intent concurrently; terminate the response after commit.",
     "Read and reconcile unknown effect independently against the source; register compensation only for verified DST@8.",
     "Submit the separately approved compensation exactly once; independently verify restored SRC@9 and preserved forward history."]
STEPS=("prepare","approve-forward","race","observe-prepare-reverse","approve-reverse","compensate")

def now():return datetime.now(timezone.utc).isoformat()

def create(api):
    OUT.mkdir(parents=True,exist_ok=True);require(not DB.exists(),"Fixture exists")
    api.install(DB)
    with closing(sqlite3.connect(DB)) as c,c:
        c.executemany("INSERT INTO teams VALUES(?,?,2)",[(TENANT,"SRC"),(TENANT,"DST")])
        c.execute("INSERT INTO work_orders VALUES(?,?,?,7)",(TENANT,ORDER,"SRC"))
        c.execute("INSERT INTO policy VALUES(?,1)",(TENANT,))
    t=datetime.now(timezone.utc)
    fixture=dict(candidate=ref(CANDIDATE),source=DB.relative_to(ROOT).as_posix(),tenant=TENANT,initial=[ORDER,"SRC",7],forward=FORWARD,
        compensation=REVERSE,environment="ISOLATED_REFERENCE",origin="SYNTHETIC",window={"from":t.isoformat(),"until":(t+timedelta(hours=3)).isoformat()},
        operations=OPS,limits=dict(orders=1,forward_approvals=1,compensation_approvals=1,concurrent_forward_submissions=4,
        missing_approval_refusals=2,compensation_submissions=1,maximum_physical_effects=2,external_network=0,external_cost=0),
        roles={"operator":"Codex /root/fullf4", "approver":"Codex /root", "independent_qa":"Codex /root/reftrial"})
    atomic(OUT/"fixture.json",encoded(fixture))

def witness():
    f=decode((OUT/"fixture.json").read_bytes())
    ptr=decode((QUEUE/"current.json").read_bytes())["ledger"];current=read(ptr)
    item=current["nodes"][PERMIT]; trial=current["nodes"][NODE]
    require(item["state"]=="ACCEPTED" and trial["state"] in ("READY","INCONCLUSIVE","REWORK") and not trial["waiting_on"],"Card not admitted")
    subject=read(item["subject"]);g=subject["grant"]
    require(subject["candidate"]==ref(CANDIDATE)==g["candidate"] and g["tenant"]==TENANT and g["operation"]==OPS and g["limits"]==f["limits"],"Different subject or budget")
    t=now();require(g["from"]<=t<g["until"],"Permit expired")
    return {"node_id":NODE,"permit":PERMIT,"central_ledger":ptr,"receipt":item["receipt"],"subject":item["subject"],"target_sha256":g["candidate"]["sha256"],
            "state":trial["state"],"checked_at":t},g

def enroll(roles,expires):
    tokens={r:secrets.token_urlsafe(32) for r in roles}
    with closing(sqlite3.connect(DB)) as c,c:
        c.executemany("INSERT INTO principals VALUES(?,?,?,?,1,?)",[(sha256(t.encode()).hexdigest(),TENANT,"w09-"+r,r,expires) for r,t in tokens.items()])
    return tokens

def inspect():
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        return dict(order=db.execute("SELECT id,team,revision FROM work_orders").fetchall(),
          effects=db.execute("SELECT intent,body_pin,old_team,new_team,before_revision,after_revision,approver,executor FROM effects ORDER BY after_revision").fetchall(),
          proposals=db.execute("SELECT intent,body_pin,requester FROM proposals ORDER BY intent").fetchall(),
          approvals=db.execute("SELECT intent,body_pin,approver FROM approvals ORDER BY intent").fetchall())

def worker(api):
    # A supervisor captures process exit, never a successful application reply.
    token,request=json.load(sys.stdin); barrier=Barrier(4)
    def submit(index):
        ticket=api.WorkOrders(DB)
        barrier.wait(timeout=15)
        answer=ticket.submit(token,request)
        return dict(connection=index,accepted=answer["state"],receipt=answer["receipt"])
    with ThreadPoolExecutor(4) as pool:completed=list(pool.map(submit,range(4)))
    atomic(OUT/"source-worker-telemetry.json",encoded(completed))
    os._exit(73)

def step(phase,api):
    index=STEPS.index(phase);file=OUT/(phase+".json")
    require(not file.exists() and (index==0 or (OUT/(STEPS[index-1]+".json")).exists()),"Incorrect phase")
    before,grant=witness();source=api.WorkOrders(DB);result={}
    expiry=datetime.fromisoformat(grant["until"]).timestamp()
    roles=("approver",) if phase in ("approve-forward","approve-reverse") else ("requester","executor","observer")
    keys=enroll(roles,expiry)
    request=FORWARD if index<3 else REVERSE
    if phase in ("prepare","observe-prepare-reverse"):
        if phase=="observe-prepare-reverse":
            require((OUT/"independent-forward.json").is_file(),"Await independent native source observation")
            result["foregoing_effect"]=source.readback(keys["observer"],FORWARD)
            require(result["foregoing_effect"]["after_revision"]==8,"Unexpected prior source effect")
        result["prior_read"]=source.readback(keys["observer"],request)
        require(result["prior_read"]["state"]=="unverified","Operation already exists")
        result["proposal"]=source.prepare(keys["requester"],request)
        try:source.submit(keys["executor"],request)
        except PermissionError as err:result["refused_without_approval"]=str(err)
        else:raise AssertionError("Missing approval accepted")
    elif phase in ("approve-forward","approve-reverse"):
        result["approved"]=source.approve(keys["approver"],request,min(time()+1800,expiry))
    elif phase=="race":
        p=subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,"--worker"],input=json.dumps([keys["executor"],FORWARD]).encode(),
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=80)
        require(p.returncode==73 and p.stdout==b"" and p.stderr==b"","Unexpected sender process outcome")
        result=dict(effect_status_at_reply="unknown",exit=p.returncode,application_response_bytes=len(p.stdout),source_observation_pending=True)
    else:
        result["accepted"]=source.submit(keys["executor"],REVERSE);result["restored"]=source.readback(keys["observer"],REVERSE)
        result["history"]=source.readback(keys["observer"],FORWARD)
        require(result["restored"]["after_revision"]==9 and result["history"]["state"]=="historical_effect","Restore not observed")
    after,_=witness()
    atomic(file,encoded(dict(phase=phase,request=request,start=before,finish=after,result=result,
                            source_snapshot=None if phase=="race" else inspect())))
    print(phase,ref(file)["sha256"])

if __name__=="__main__":
    with TemporaryDirectory(prefix="eaief-w09-module-") as temp:
        key="adapters/work_orders/__init__.py"
        with ZipFile(CANDIDATE) as z:
            raw=z.read(key);assert sha256(raw).hexdigest()==json.loads(z.read("inventory.json"))[key]
        module=Path(temp)/key;module.parent.mkdir(parents=True);module.write_bytes(raw);sys.path.insert(0,temp)
        import adapters.work_orders as api
        cmd=sys.argv[1]
        if cmd=="setup":create(api)
        elif cmd=="--worker":worker(api)
        else:step(cmd,api)
