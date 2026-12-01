"""Physically populate the signed object/edge grid and measure queueing and keyed local read latencies."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
import json
import math
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import perf_counter_ns, process_time


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    cells=[]
    with tempfile.TemporaryDirectory(prefix="eaief-graph-capacity-") as tmp, gzip.open(out/"requests.jsonl.gz","wt",encoding="utf8") as raw:
        for size in (1000,10000,100000):
            db=Path(tmp,str(size)+".sqlite")
            with closing(sqlite3.connect(db)) as writer:
                writer.executescript("create table object(id integer primary key,tenant int not null);"
                                     "create table edge(src int, ordinal int, dst int,primary key(src,ordinal)) without rowid;"
                                     "create table slot(n integer primary key);")
                writer.executemany("insert into object values(?,?)",((n,n%2) for n in range(size)))
                writer.executemany("insert into slot values(?)",((n,) for n in range(1,101)))
                writer.commit()
                prev=0
                for factor in (1,10,100):
                    build=perf_counter_ns();cpu=process_time()
                    writer.execute("insert into edge select id,n,(id+2*n)%? from object cross join slot where n>? and n<=?",
                                   (size,prev,factor))
                    writer.commit()
                    object_count=writer.execute("select count(*) from object").fetchone()[0]
                    edge_count=writer.execute("select count(*) from edge").fetchone()[0]
                    assert (object_count,edge_count)==(size,size*factor)
                    build_seconds=(perf_counter_ns()-build)/1e9
                    build_cpu=process_time()-cpu
                    prev=factor
                    for width in (1,10,50):
                        def observe(seq,arrived):
                            started=perf_counter_ns();key=(seq*1597)%size
                            tenant=(key%2 if seq%8 else 1-key%2)
                            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as reader:
                                r=reader.execute("select edge.dst from object join edge on edge.src=object.id "
                                                 "where object.id=? and object.tenant=? order by edge.ordinal",(key,tenant)).fetchall()
                            done=perf_counter_ns()
                            expected=[((key+2*n)%size,) for n in range(1,factor+1)] if key%2==tenant else []
                            assert r==expected
                            return dict(objects=size,edge_factor=factor,workers=width,seq=seq,source_id=key,tenant=tenant,
                                        status="allow" if key%2==tenant else "deny",neighbors=len(r),arrival_ns=arrived,
                                        queue_ms=(started-arrived)/1e6,total_ms=(done-arrived)/1e6)
                        begin=perf_counter_ns();cpu=process_time()
                        with ThreadPoolExecutor(width) as pool:
                            futures=[pool.submit(observe,i,perf_counter_ns()) for i in range(max(8,width*3))]
                            samples=[f.result() for f in futures]
                        duration=(perf_counter_ns()-begin)/1e9
                        for row in samples:raw.write(json.dumps(row)+"\n")
                        ms=sorted(r["total_ms"] for r in samples)
                        cells.append(dict(objects=object_count,edges=edge_count,factor=factor,workers=width,
                                          samples=len(ms),allowed=sum(r["status"]=="allow" for r in samples),
                                          denied=sum(r["status"]=="deny" for r in samples),wall_s=duration,
                                          cpu_s=process_time()-cpu,throughput_per_second=len(ms)/duration,
                                          p95_ms=ms[math.ceil(.95*len(ms))-1],queue_max_ms=max(r["queue_ms"] for r in samples),
                                          storage_bytes=db.stat().st_size,build_seconds=build_seconds,build_cpu_s=build_cpu))
                    print(size,factor,edge_count,flush=True)
    (out/"cells.json").write_text(json.dumps(cells,indent=2)+"\n",encoding="utf8")
    assert len(cells)==27


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
