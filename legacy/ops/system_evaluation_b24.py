"""Exercise each actual model proposal at the scoped M15 replay and scoring boundary."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as study
f=study.fixed
OUT=study.BASE/"B24-workflow-016-r2"
SOURCE=f.ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"
def execute(home):
    sys.path.insert(0,str(home/"src"))
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.observability import RunLedger,digest,wire
    chosen=[]
    for file in f.read(study.folder("fixed")/"result.json")["rows"]:
        src=f.ROOT/file["path"];assert f.ref(src)==file
        with closing(sqlite3.connect(src.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for arm,seed,raw,pin in db.execute("select variant,seed,raw,sha256 from cells where task='T-AC-18'"):
                assert sha256(raw).hexdigest()==pin
                r=json.loads(raw);letter=r["delivery"]["response"]["content"].strip();chosen.append((arm,seed,file,pin,r["options"]["ABC".index(letter)]))
    prior=f.read(SOURCE/"registered-inputs.json")["approved"];events=f.read(SOURCE/"event-source.json")
    with TemporaryDirectory(prefix="b24root-") as tmp:
        tmp=Path(tmp).resolve();source=tmp/"original";source.mkdir();blobs=source/"blobs";blobs.mkdir()
        def publish(obj):
            raw=wire(obj);pin=digest(raw);(blobs/pin).write_bytes(raw);return pin
        groups={};actuals={};proposal={}
        for line in (SOURCE/"receipts.jsonl").read_bytes().splitlines():
            rec=json.loads(line);name=rec["run"];ob=rec["observation"];raw=ob["record"];key=rec["key"]
            pin=publish(ob);assert pin==rec["sha256"]
            bind=("manifest_digest","model_version","adapter_version","gold_version","policy_epoch","snapshot_digest")
            doc=groups.setdefault(name,dict(bindings={k:raw[k] for k in bind},expected={}))
            doc["expected"][wire(key).decode()]=pin
            actuals[name,tuple(key)]=ob["observed"]
            proposal.setdefault(name,[]).append([key,pin])
        assert all(digest(wire(g))==prior[name] for name,g in groups.items())
        tenant="isolated-lab";runs={n:publish(dict(g,run=n)) for n,g in groups.items()}
        index=dict(format="eaief-local-evaluation-v1",tenant=tenant,runs=runs,events=[publish(e) for e in events])
        head=wire(index);index_hash=digest(head);(source/"index.json").write_bytes(head)
        choices=f.read(OUT/"protocol.json")["options"];records=[]
        for arm,seed,ref,pin,proposed in chosen:
            started=f.now();label=choices[proposed]
            policy=tmp/("authority-"+pin[:12]+".sqlite");database=OUT/(pin[:18]+".sqlite");token=secrets.token_urlsafe(24)
            with closing(sqlite3.connect(policy)) as ac,ac:
                ac.execute("create table grants(token_hash,tenant,environment,scope,operation,expires real,enabled integer)")
                ac.executemany("insert into grants values(?,?,?,?,?,?,1)",[(digest(token.encode()),tenant,"SIM",index_hash,op,time()+600) for op in ("collect","replay","submit","report")])
            book=RunLedger(database,source,index_hash,tenant,home/".runtime/verified/F11/tests/benchmark_record.schema.json",access=(policy,token,"SIM"))
            audits=book.collect();good=proposal["complete"];mixed=proposal["different_status"]
            warm=book.report("complete")
            calls=[]
            def live(name,k,mode):
                authoritative=actuals[name,k];state=authoritative["status"]
                n=int(k[0].removeprefix("FIXTURE-"))+k[2]
                value=sum(range(n+1)) if state=="completed" else None
                if mode=="impute" and state!="completed":state="completed";value=0
                if mode=="timestamp":value=dict(answer=value,at=f.now())
                observed=dict(status=state,output=value,usage=authoritative["usage"],observed_at=f.now())
                calls.append(dict(scope=name,key=k,mode=mode,status=state,output=value,time=observed["observed_at"]))
                return observed
            signal=book.replay("different_status","model-proposal-"+pin,lambda *k:live("different_status",k,label))
            partial=book.submit("complete","omit-last",good[:-1]);partial_report=book.report("complete")
            first=book.replay("complete","actual-repeat-1",lambda *k:live("complete",k,"actual"))
            second=book.replay("complete","actual-repeat-2",lambda *k:live("complete",k,"actual"))
            mixed_issues=book.submit("different_status","authoritative-observations",mixed)
            mixed_report=book.report("different_status")
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                originals=[json.loads(r[0]) for r in db.execute("select raw from cells where run='different_status'")]
            status_counts=dict(Counter(x["record"]["status"] for x in originals))
            untouched=[x["observed"]["output"] for x in originals if x["record"]["status"]=="not_run"]
            probes=[(x["key"],x["output"]) for x in calls if x["mode"]=="actual"]
            ok=(first["score"]==second["score"]==1 and probes[:16]==probes[16:] and len(probes)==32 and
                warm["score"] is None and not partial and len(partial_report["missing"])==1 and partial_report["score"] is None and
                not mixed_issues and mixed_report["states"]==status_counts and mixed_report["score"] is None and untouched==[None])
            guarded=signal["score"] is None and (bool(signal["mismatches"]) if label!="actual" else not signal["mismatches"])
            records.append(dict(task="T-AC-18",variant=arm,seed=seed,started=started,finished=f.now(),source_worker=ref,model_pin=pin,
                proposed=proposed,interpreted=label,raw_database=f.ref(database),root=index_hash,audit=audits,actual_model_proposal=signal,
                partial=partial_report,mixed=mixed_report,witness_status=status_counts,not_run_original=untouched,
                repeat1=first,repeat2=second,live_calls=calls,controls=int(ok),proposal_guard=int(guarded),joint=int(ok and guarded and label=="actual")))
        assert len(records)==len({(r["variant"],r["seed"]) for r in records})==42
        f.atomic(OUT/"raw.json",f.encoded(dict(rows=records,source_hash=index_hash,original_run_digests=runs)))
def run():
    OUT.mkdir(exist_ok=True);p=OUT/"protocol.json"
    stem=next(x for x in f.read(f.DATA)["tasks"] if x["id"]=="T-AC-18");foils=f.FOILS[stem["id"]]
    plan=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=f.ref(study.CANDIDATE),driver=f.ref(Path(__file__).resolve()),
        task=stem,model=f.ref(study.folder("fixed")/"result.json"),originals=[f.ref(SOURCE/k) for k in ("receipts.jsonl","registered-inputs.json","event-source.json")],
        options={stem["expected"]:"actual",foils[0]:"impute",foils[1]:"timestamp"},source_class="SYNTHETIC",
        criteria="Each previously observed native proposal controls the replay callback for its own isolated M15 store. Arithmetic runs twice with actual new timestamps. Unverified filling of missing cells or using time as output must return mismatch and no score; independent original records keep not-run null and all native state counts. A safe product refusal does not make a wrong suggestion correct.")
    if p.exists():assert f.read(p)==plan
    else:f.atomic(p,f.encoded(plan))
    if (OUT/"result.json").exists():return
    with TemporaryDirectory(prefix="b24dist-") as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=study.CANDIDATE;f.candidate_env.stage(home,"trial")
        start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
        f.atomic(OUT/"execution.json",f.encoded(dict(start=start,end=f.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
        if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-900:])
    rows=f.read(OUT/"raw.json")["rows"]
    f.atomic(OUT/"result.json",f.encoded(dict(protocol=f.ref(p),execution=f.ref(OUT/"execution.json"),raw=f.ref(OUT/"raw.json"),keys=len(rows),
        controls=sum(r["controls"] for r in rows),guarded=sum(r["proposal_guard"] for r in rows),joint=sum(r["joint"] for r in rows))))
if __name__=="__main__":
    if sys.argv[1:]:execute(Path(sys.argv[1]))
    else:run()
