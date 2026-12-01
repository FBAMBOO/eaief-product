"""Open-loop paced SQLite fixture. Capture receipt on a concurrent client reader."""
from contextlib import closing
import gzip
import json
import math
import multiprocessing as mp
from pathlib import Path
import platform
import queue
import sqlite3
import sys
import tempfile
import threading
import time

def serve(inp, path, jobs, acks, limit):
    sys.path.insert(0,str(inp/"E3/capacity"))
    from batch import persist
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from native_images import loaded_images
    with closing(sqlite3.connect(path)) as db:
        db.execute("pragma synchronous=FULL")
        acks.put(("ready",sqlite3.sqlite_version,loaded_images()))
        while True:
            x=jobs.get()
            if x is None:return
            batch=[x];cutoff=time.perf_counter_ns()+2_000_000
            while len(batch)<limit:
                seconds=(cutoff-time.perf_counter_ns())/1e9
                if seconds<=0:break
                try:
                    x=jobs.get(timeout=seconds)
                except queue.Empty:break
                if x is None:raise RuntimeError("stop before drain")
                batch.append(x)
            begin=time.perf_counter_ns()
            statuses=persist(db,batch)
            acks.put((batch,statuses,begin,time.perf_counter_ns(),time.process_time_ns()))

def main(inp,out):
    import hashlib
    sys.path.insert(0,str(inp/"E1/labs/operations"))
    from capacity import provision,reconcile
    out.mkdir(parents=True,exist_ok=False)
    ctx=mp.get_context("spawn");summary=[]
    with tempfile.TemporaryDirectory(prefix="eaief-arrival-") as tmp,gzip.open(out/"arrivals.jsonl.gz","wt",encoding="utf8") as log:
        for rate in (400,1600):
            for rep,limit in ((0,1),(0,16),(1,16),(1,1)):
                n=rate*2
                path=Path(tmp)/f"{rate}-{rep}-{limit}.db";provision(path,100000)
                jobs,acks=ctx.Queue(),ctx.Queue()
                proc=ctx.Process(target=serve,args=(inp,path,jobs,acks,limit));proc.start()
                try:
                    ready,version,images=acks.get(timeout=20);assert ready=="ready"
                    if rep==0 and limit==1:
                        for image in images:
                            with Path(image["path"]).open("rb") as binary:image["sha256"]=hashlib.file_digest(binary,"sha256").hexdigest()
                        (out/f"worker-images-{rate}.json").write_text(json.dumps(images,indent=2),"utf8")
                    rows={};dispatched={};errors=[]
                    def collect():
                        try:
                            while len(rows)<n:
                                batch,states,begin,end,cpu=acks.get(timeout=20)
                                receipt=time.perf_counter_ns()
                                for seq,state in zip(batch,states,strict=True):
                                    assert seq not in rows
                                    assert state==("deny" if seq%11==0 else "allow")
                                    rows[seq]={"status":state,"begin_ns":begin,"commit_ns":end,"reply_ns":receipt,
                                               "worker_cpu_ns":cpu,"group_n":len(batch)}
                        except Exception as exc:errors.append(repr(exc))
                    thread=threading.Thread(target=collect);thread.start()
                    start=time.perf_counter_ns()+40_000_000
                    for seq in range(1,n+1):
                        due=start+(seq-1)*1_000_000_000//rate
                        delay=(due-time.perf_counter_ns())/1e9
                        if delay>0:time.sleep(delay)
                        dispatched[seq]=(due,time.perf_counter_ns())
                        jobs.put(seq)
                    thread.join(40)
                    if errors or len(rows)!=n:raise RuntimeError((errors,len(rows),n))
                    jobs.put(None);proc.join(10)
                    assert proc.exitcode==0
                    delays={"dispatch":[],"queue":[],"commit_ack":[],"client_reply":[]};events=[]
                    for seq,r in sorted(rows.items()):
                        due,sent=dispatched[seq]
                        log.write(json.dumps(dict(rate=rate,repeat=rep,limit=limit,seq=seq,due_ns=due,enqueue_ns=sent,**r))+"\n")
                        events.extend(((sent,1),(r["begin_ns"],-1)))
                        for k,ns in (("dispatch",sent-due),("queue",r["begin_ns"]-sent),("commit_ack",r["commit_ns"]-due),("client_reply",r["reply_ns"]-due)):
                            delays[k].append(ns/1e6)
                    q=high=0
                    for _,delta in sorted(events):
                        q+=delta;high=max(high,q)
                    quantiles={k:{str(p):sorted(v)[math.ceil(n*p)-1] for p in (.5,.95,.99,1)} for k,v in delays.items()}
                    summary.append(dict(rate=rate,repeat=rep,limit=limit,attempted=n,received=n,queue_high=high,latency_ms=quantiles,
                                        worker_cpu_ns=max(r["worker_cpu_ns"] for r in rows.values()),db=reconcile(path,[(1,n+1)]),
                                        python=platform.python_version(),sqlite=version))
                finally:
                    if proc.is_alive():proc.terminate();proc.join(5)
                    jobs.close();acks.close()
    (out/"summary.json").write_text(json.dumps(summary,indent=2),"utf8")
if __name__=="__main__":main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]))
