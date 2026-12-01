"""Measure the installed M02 reference lookup at the three physical object counts and three concurrency levels."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import gzip
import json
from math import ceil
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,read,ref,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
SIZES=(1000,100000,1000000)
WIDTHS=(1,10,50)


def fixture(db,lo,hi):
    # The named setup authority populates durable synthetic references and source grants. Measured reads use the public product.
    query="""WITH RECURSIVE source_no(n) AS (SELECT ? UNION ALL SELECT n+1 FROM source_no WHERE n+1<?)
       INSERT INTO ref_record SELECT CASE WHEN n%2=0 THEN 'east' ELSE 'west' END,'source',printf('asset-%07d',n),1,
       json_object('tenant',CASE WHEN n%2=0 THEN 'east' ELSE 'west' END,'kind','source','id',printf('asset-%07d',n),'revision',1,'batch',n/1024),
       (n%8=0) FROM source_no"""
    with db:
        db.execute(query,(lo,hi))
        db.execute("""INSERT INTO ref_reader SELECT tenant,'reader','source',id,1,4102444800 FROM ref_record
               WHERE id>=? AND id<?""",(f"asset-{lo:07d}",f"asset-{hi:07d}"))
        assert db.execute("SELECT (SELECT count(*) FROM ref_record), (SELECT count(*) FROM ref_reader)").fetchone()==(hi,hi)


def examine(home,out):
    sys.path.insert(0,str(home/"src"))
    from eaief.registry import TypeRegistry,initialize
    source=home/"source.sqlite";initialize(source)
    tokens={t:secrets.token_urlsafe(28) for t in ("east","west")}
    contracts=ROOT/".runtime/verified/F11/contracts"
    access={t:TypeRegistry(contracts,source,key) for t,key in tokens.items()}
    with closing(sqlite3.connect(source)) as db,db:
        db.executemany("INSERT INTO session_binding VALUES(?,?,?,'analyst','SIM',4102444800)",
            [(sha256(key.encode()).hexdigest(),t,"reader") for t,key in tokens.items()])
    previous=0
    for n in SIZES:
        with closing(sqlite3.connect(source)) as db:fixture(db,previous,n)
        previous=n
        # Each scale has a distinct, inspectable native fixture for independent count and result verification.
        archive=out/f"objects-{n}.sqlite.gz"
        with source.open("rb") as src,gzip.open(archive,"xb",compresslevel=1) as dst:shutil.copyfileobj(src,dst)
        for width in WIDTHS:
            rows=[]
            def lookup(seq,arrived):
                k=(seq*1597+width*32)%n;t="east" if k%2==0 else "west"
                obj=dict(tenant=t,kind="source",id=f"asset-{k:07d}",revision=1);begin=perf_counter_ns()
                try:body=access[t].resolve(obj);outcome="returned"
                except ValueError as exc:body=None;outcome=str(exc)
                end=perf_counter_ns()
                return dict(sequence=seq,key=k,tenant=t,outcome=outcome,body=body,arrival=arrived,start=begin,end=end)
            with ThreadPoolExecutor(width) as workers:
                futures=[workers.submit(lookup,j,perf_counter_ns()) for j in range(max(50,width*4))]
                rows=[f.result() for f in futures]
            name=f"objects-{n}-workers-{width}.json"
            p95=sorted((r["end"]-r["arrival"])/1e6 for r in rows)[ceil(.95*len(rows))-1]
            ok=all(r["outcome"]=="REFERENCE_HIDDEN" and r["body"] is None if r["key"]%8==0 else
                   r["outcome"]=="returned" and r["body"]==dict(tenant=r["tenant"],kind="source",id=f"asset-{r['key']:07d}",revision=1,batch=r["key"]//1024) for r in rows)
            save(out/name,dict(objects=n,workers=width,rows=rows,p95_end_to_end_ms=p95,expected_outcomes_match=ok,source=ref(archive)))
            if not ok:raise AssertionError(name)


def run(ver,attempt):
    base,pkg=paths(ver);subject=ref(pkg)
    ledger_pin=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/ledger_pin["path"]);scope=ledger["nodes"]["S-SCOPE-W13-T03"]
    assert ledger["reference_candidate"]==subject and scope["state"]=="AUTO_ADMITTED"
    out=base/"registry-capacity"/attempt;out.mkdir(parents=True)
    plan=out/"registration.json"
    save(plan,dict(revision="CR-F2-005",candidate=subject,registered_at=now(),ledger=ledger_pin,scope=scope["receipt"],runner=ref(SELF),
        subjects=list(SIZES),concurrency=list(WIDTHS),population="Two synthetic tenants, one separately provisioned source reference+read grant for each physical object, every eighth source revoked. Public TypeRegistry.resolve on staged product.",
        count="max(50,4*concurrency) requests per cell",target_p95_queue_plus_read_ms=500,criteria="Every authorized physical record must match the deterministic source and all previously withdrawn rows must remain unavailable; include every queued request.",
        qualification="Single local device and indexed reference lookup only; product-wide load and named deployments require their own evidence."))
    begin=now()
    with TemporaryDirectory(prefix="eaief-registry-load-") as tmp,ZipFile(pkg) as product:
        home=Path(tmp).resolve();index=json.loads(product.read("inventory.json"))
        for name in ("src/eaief/registry/__init__.py","src/eaief/registry/schema.sql"):
            data=product.read(name);assert sha256(data).hexdigest()==index[name];dest=home/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
        proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],cwd=home,capture_output=True,timeout=900)
        (out/"run.log").write_bytes(proc.stdout+proc.stderr)
    save(out/"execution.json",dict(registration=ref(plan),candidate=subject,started_at=begin,ended_at=now(),exit=proc.returncode,raw=[ref(f) for f in sorted(out.glob("*")) if f.is_file() and f!=plan]))
    assert proc.returncode==0,proc.returncode


if __name__=="__main__":
    if sys.argv[1]=="worker":examine(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(*sys.argv[1:])

