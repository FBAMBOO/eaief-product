"""Observe independent business signatures, canonical request bytes and one concurrent receipt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from threading import Barrier


def experiment(home,out):
    sys.path.insert(0,str(home/"src"))
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    from eaief.approval import ApprovalService,digest,provision
    keys={k:Ed25519PrivateKey.generate() for k in ("requester","approver","executor")}
    public={k:v.public_key().public_bytes_raw() for k,v in keys.items()}
    store=out/"source.sqlite"
    provision(store,"SIM-A","source-one",3,7,public)
    req=dict(operation="F06-order",tenant="SIM-A",subject="requester",target="source-one",environment="isolated-sim",
             revision=7,epoch=3,purpose="bounded-test",effect="append-marker",params=dict(quantity=1))
    grant=dict(request=digest(req),expires=20,**{"from":5},signer="approver",subject="requester",delegate="executor",max_quantity=2)
    objects=[req,grant,dict(approval=digest(grant),request=digest(req))]
    sig=[key.sign(rfc8785.dumps(obj)) for key,obj in zip(keys.values(),objects)]
    # These fixed business messages contain strings, dictionaries and safe integers.
    # ECMAScript sorting/serialization independently checks their canonical representation.
    js=("let s='';process.stdin.on('data',x=>s+=x).on('end',()=>{"
        "function norm(x){if(Array.isArray(x))return x.map(norm);if(x!==null&&typeof x==='object')"
        "return Object.fromEntries(Object.keys(x).sort().map(k=>[k,norm(x[k])]));return x;}"
        "console.log(JSON.stringify(JSON.parse(s).map(x=>JSON.stringify(norm(x)))));});")
    result=subprocess.run(["node","-e",js],input=json.dumps(objects).encode(),capture_output=True,check=True)
    native=json.loads(result.stdout)
    assert [s.encode() for s in native]==[rfc8785.dumps(obj) for obj in objects]
    signatures=dict(zip(("request_signature","approval_signature","dispatch_signature"),sig))
    barrier=Barrier(4)
    def submit(_):
        service=ApprovalService(store,clock=lambda:10)
        barrier.wait(timeout=10)
        return service.submit(req,grant,**signatures)
    with ThreadPoolExecutor(4) as pool:
        replies=sorted(pool.map(submit,range(4)))
    assert replies==["already-committed"]*3+["committed"]
    late=ApprovalService(store,clock=lambda:25).submit(req,grant,**signatures)
    with closing(sqlite3.connect(store.as_uri()+"?mode=ro",uri=True)) as db:
        rows=db.execute("SELECT tenant,operation,target,request_sha256,approval_sha256,quantity FROM approval_effect").fetchall()
        counts=dict(db.execute("SELECT outcome,count(*) FROM approval_audit GROUP BY outcome"))
    assert len(rows)==1 and late=="denied" and counts=={"committed":1,"already-committed":3,"denied":1}
    output=dict(objects=objects,canonical=native,public={k:v.hex() for k,v in public.items()},signatures=[v.hex() for v in sig],
                replies=replies,expired=late,effects=rows,audit_counts=counts,canonical_sha256=[sha256(s.encode()).hexdigest() for s in native])
    (out/"observations.json").write_text(json.dumps(output,indent=2),"utf8")


def run():
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import system_dispatch as d
    from reference_dispatch import decode,read,ref,require,encoded,atomic
    sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    key="W12-F06"
    pointer=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger=read(pointer)
    scope=ledger["nodes"]["S-SCOPE-"+key]
    require(not ledger["nodes"][key]["waiting_on"] and scope["state"]=="AUTO_ADMITTED","Missing scope")
    base=d.RUN/"findings"/key
    base.mkdir(exist_ok=True,parents=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    clock=datetime.now(timezone.utc)
    plan=dict(revision=d.REVISION,candidate=ledger["reference_candidate"],node=key,ledger=pointer,scope=scope["receipt"],
              cards=ref(d.BASE/"tasks/session_cards.json"),runner=ref(Path(__file__).resolve()),
              registered_at=clock.isoformat(),until=(clock+timedelta(minutes=5)).isoformat(),isolation="Local synthetic order, four separate transactions",
              expected=dict(branches=["action","query","engineering"],positive_effects=1,duplicates=3,expired_effects=0,
                            direct_scope="business approval and durable source consumption; typed planners independently evidenced by original scenario receipts"))
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        tmp=Path(gettempdir()).resolve()
        with TemporaryDirectory(prefix="e3f06-") as temp:
            home=Path(temp).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            proc=subprocess.run([tmp/"e3q11a/service/python.exe","-I","-B","-X","utf8",__file__,home,out],cwd=home,capture_output=True,
                                env=dict(os.environ,TEMP=str(tmp),TMP=str(tmp)),timeout=120)
            atomic(out/"output.log",proc.stdout+proc.stderr)
            require(proc.returncode==0,"Approval test failed: "+str(out/"output.log"))
        end.update(outcome="OBSERVED",raw=[ref(out/"source.sqlite"),ref(out/"observations.json")])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    if len(sys.argv)==1: run()
    else: experiment(Path(sys.argv[1]),Path(sys.argv[2]))
