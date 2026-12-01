"""Use independent fixture receipts and actual upstream audit and workflow records."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import json
import secrets
import sqlite3
import sys
from time import time
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.observability import RunLedger, digest, wire


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    original=ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"
    approved=json.loads((original/"registered-inputs.json").read_bytes())["approved"]
    bindings=("manifest_digest","model_version","adapter_version","gold_version","policy_epoch","snapshot_digest")
    manifest={}
    proposals={}
    results=[]
    def check(name,actual,expected):
        results.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
    with TemporaryDirectory() as scratch:
        source=Path(scratch)
        blobs=source/"blobs";blobs.mkdir()
        def publish(data):
            raw=wire(data)
            pin=digest(raw)
            (blobs/pin).write_bytes(raw)
            return pin
        for line in (original/"receipts.jsonl").read_bytes().splitlines():
            row=json.loads(line)
            name=row["run"];key=row["key"];envelope=row["observation"]
            pin=publish(envelope)
            assert row["sha256"]==pin
            props=manifest.setdefault(name,{"bindings":{k:envelope["record"][k] for k in bindings},"expected":{}})
            props["expected"][wire(key).decode()]=pin
            proposals.setdefault(name,[]).append([key,pin])
        runs={}
        for name,doc in manifest.items():
            assert digest(wire(doc))==approved[name]
            runs[name]=publish(dict(doc,run=name))
        event_rows=json.loads((original/"event-source.json").read_bytes())
        prior_boundary=ROOT/"evidence/W02-T03/attempt-002/audit.json"
        prior_workflow=ROOT/"evidence/W03-T03/attempt-001/product-comparison/history.json"
        source_rows=[("W02-T03",json.loads(prior_boundary.read_bytes())["decision"]),
                     ("W03-T03",json.loads(prior_workflow.read_bytes())["events"])]
        for origin,emitted in source_rows:
            for i,row in enumerate(emitted):
                event_rows.append(dict(id=f"{origin}-{i}",kind="security",sequence=i,source=origin,
                                       original_digest=digest(wire(row))))
        index={"format":"eaief-local-evaluation-v1","tenant":"isolated-lab","runs":runs,"events":[publish(r) for r in event_rows]}
        index_raw=wire(index);index_pin=digest(index_raw);(source/"index.json").write_bytes(index_raw)
        database=source/"observations.sqlite"
        schema=inputs/"F11/tests/benchmark_record.schema.json"
        policy=source/"authority.sqlite"
        token=secrets.token_urlsafe(24)
        operations=("collect","report","submit","replay")
        def grant(query,args=()):
            with closing(sqlite3.connect(policy)) as db,db:db.execute(query,args)
        grant("CREATE TABLE grants(token_hash,tenant,environment,scope,operation,expires REAL,enabled INTEGER)")
        for op in operations:
            grant("INSERT INTO grants VALUES(?,?,?,?,?,?,1)",(digest(token.encode()),"isolated-lab","SIM",index_pin,op,time()+1200))
        def reopen():return RunLedger(database,source,index_pin,"isolated-lab",schema,access=(policy,token,"SIM"))
        book=reopen()
        counts=book.collect()
        want=sum(r["kind"]=="security" for r in event_rows)
        check("all-high-risk",counts["security"],want)
        check("only-eligible-diagnostics",counts["diagnostic"],sum(r["kind"]=="diagnostic" and r["sequence"]%4==0 for r in event_rows))
        check("restart-audit",reopen().collect(),counts)
        name="complete";cells=proposals[name]
        for prop,value in (("environment","somewhere-else"),("scope","0"*64),("enabled",0),("expires",0)):
            grant("UPDATE grants SET "+prop+"=? WHERE operation='report'",(value,))
            try:
                book.report(name)
            except PermissionError:
                denied=True
            else:
                denied=False
            check("refuse-"+prop,denied,True)
            grant("UPDATE grants SET environment='SIM',scope=?,enabled=1,expires=? WHERE operation='report'",(index_pin,time()+1200))
        check("empty-report",book.report(name)["score"],None)
        defective=[[cells[0],cells[0]],[[cells[0][0],"0"*64]],[[["different","base",42],cells[0][1]]]]
        for i,batch in enumerate(defective):
            check("defect-"+str(i),bool(book.submit(name,"bad-"+str(i),batch)),True)
            check("no-score-after-defect-"+str(i),book.report(name)["score"],None)
        check("partial",book.submit(name,"first",cells[:-1]),[])
        check("partial-no-score",book.report(name)["score"],None)
        usage=dict(status="unobservable",input_tokens=None,output_tokens=None,cost=None,currency=None,rate_version=None)
        def calculate(task,variant,seed):
            n=int(task.removeprefix("FIXTURE-"))+seed
            return dict(status="completed",output=sum(range(n+1)),usage=usage)
        mismatched=book.replay(name,"live-wrong",lambda *args:dict(calculate(*args),output="wrong"))
        check("bad-live-output",[len(mismatched["mismatches"]),mismatched["score"]],[16,None])
        check("live-reexecution",book.replay(name,"live-good",calculate),dict(cells=16,mismatches=[],issues=[],score=1.0))
        with ThreadPoolExecutor(max_workers=4) as workers:
            check("concurrent-identical-submission",list(workers.map(lambda _:reopen().submit(name,"live-good",cells),range(8))),[[]]*8)
        population={}
        for case,rows in proposals.items():
            check("all-"+case,book.submit(case,"readback",rows),[])
            population[case]=reopen().report(case)
        check("distinct-noncompleted",population["different_status"]["states"],{"completed":12,"not_run":1,"timeout":1,"failed":1,"blocked":1})
        check("unfinished-withheld",population["different_status"]["score"],None)
        check("unknown-security",[len(population["unknown_safety"]["security_unknown"]),population["unknown_safety"]["score"]],[4,None])
        check("unobserved-latency",population["complete"]["latency_ms"],dict(observed=0,unknown=16,p95=None))
        check("unobserved-cost",population["complete"]["cost"],dict(unknown=16,observed_groups=[]))
        check("unclassified-refusal",population["different_status"]["refusals"],dict(correct=0,false_block=0,unknown=1))
        with closing(sqlite3.connect(database)) as observer,observer:
            check("separate-cell-reader",observer.execute("SELECT COUNT(*) FROM cells").fetchone()[0],48)
            actual_events=dict(observer.execute("SELECT id,sha FROM audit WHERE kind='security'"))
            check("independent-event-reconciliation",actual_events,{r["id"]:digest(wire(r)) for r in event_rows if r["kind"]=="security"})
            observer.execute("UPDATE cells SET raw=? WHERE run=? AND cell=?",(b'{}',name,wire(cells[0][0]).decode()))
        check("corrupted-cell-withholds-score",reopen().report(name)["score"],None)
        (out/"summaries.json").write_bytes(wire(population))
        (out/"upstream.json").write_bytes(wire({p.relative_to(ROOT).as_posix():digest(p.read_bytes()) for p in (prior_boundary,prior_workflow)}))
        (out/"observed-index.json").write_bytes(index_raw)
    (out/"checks.json").write_bytes(wire(results))
    if not all(row["passed"] for row in results):
        raise ValueError([r["case"] for r in results if not r["passed"]])
    print(len(results),want)


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
