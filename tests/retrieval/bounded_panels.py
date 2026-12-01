"""Run both signed regression panels against a real catalog, separate vector worker and local PG."""
from collections import defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
from time import perf_counter

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/catalog")]
from eaief.catalog import Catalog
from eaief.retrieval.bounded import BoundedRetrieval, parser
from source_fixture import claim, provision, publish


SOURCES={"A-public":("site_east","sql"),"A-both":("site_east","file"),
         "B-public":("site_west","sql"),"B-both":("site_west","file")}


def lines(path):
    return [json.loads(v) for v in path.read_bytes().splitlines()]


def run(inputs,pg,vector,model,reference,out):
    out.mkdir(parents=True,exist_ok=False)
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    queries=[]
    requested=defaultdict(set)
    gold={}
    lexical={}
    direct={}
    for panel in ("panel5","panel8"):
        source=inputs/"E3/review"/panel
        for row in lines(source/"inputs.jsonl"):
            queries.append((panel,row))
        reference_dir=reference/panel
        direct.update({(panel,row["key"]):row for row in lines(reference_dir/"candidate.jsonl")})
        lexical.update({(panel,row["key"]):row for row in lines(reference_dir/"lexical.jsonl")})
        gold.update({(panel,row["key"]):row for row in lines(source/"gold.jsonl")})
    # Materialize the baseline's working set and independently chosen additional directory rows.
    # The catalog generator uses the signed partition/revision formula; gold labels are used only in scoring.
    for panel,row in queries:
        requested[row["principal"]].update(direct[panel,row["key"]]["rank"])
    for principal in SOURCES:
        requested[principal].update(range(2,258,2))
    raw=[]
    lifecycle=[]
    with provision(ROOT,inputs,pg,out,mappings={"principal":"principal","descriptor":"descriptor"}) as resources:
        clients,authority,observer,_=resources
        catalogs={}
        for principal,(tenant,source_id) in SOURCES.items():
            registry,store,refs=clients[tenant]
            catalog=Catalog(store,registry,refs[source_id])
            catalogs[principal]=catalog
            namespace=tenant+"/"+source_id
            grant={"principal":principal,"namespace":namespace,"profile":"E3-P05-v8"}
            publish(authority,tenant,source_id,"retrieval-grant",claim(grant,1,0,end=2**40,field="principal"))
            catalog.capture("retrieval-grant",1)
            parts={"A-public":{0},"A-both":{0,1},"B-public":{2},"B-both":{2,3}}[principal]
            for identifier in sorted(requested[principal]):
                part=(identifier-2)%8//2
                if identifier < 2 or identifier%2 or part not in parts:
                    continue
                entity="id:"+str(identifier)
                publish(authority,tenant,source_id,entity,claim({"entry":identifier},2,0,end=2**40,field="descriptor"))
                catalog.capture(entity,2)
        source_counts=observer.execute("SELECT tenant::text,source_key,count(*) FROM eaief_catalog.source_evidence GROUP BY 1,2 ORDER BY 1,2").fetchall()
        registry,store,refs=clients["site_east"]
        catalogs["unregistered"]=Catalog(store,registry,refs["api"])
        for size in (1000,100000,1000000):
            with parser(vector,inputs,model,size) as search:
                ports={p:BoundedRetrieval(c,search) for p,c in catalogs.items()}
                for panel,row in queries:
                    if row["scale"]!=size: continue
                    principal=row["principal"]
                    key=(panel,row["key"])
                    start=perf_counter()
                    port=ports[principal]
                    answer=port.lookup(port.namespace,row["query"],1,1)
                    elapsed=1000*(perf_counter()-start)
                    wanted=gold[key]
                    expected=wanted["expected"]
                    raw.append(dict(panel=panel,scale=size,key=row["key"],cluster=wanted["cluster"],family=wanted["stratum"],
                                    positive=bool(expected),expected=expected,observed=answer["rank"],
                                    evidence=[v["evidence"]["sha256"] for v in answer["items"]],
                                    parser_rank=direct[key]["rank"],lexical_rank=lexical[key]["rank"],ms=elapsed,
                                    passed=answer["rank"]==expected and direct[key]["rank"]==expected))
                if size==1000:
                    port=ports["A-public"]
                    for name,ns,query,as_of in (("wrong-namespace","unspecified","id:98",1),
                            ("untyped-time",port.namespace,"id:98",True),("unknown-id",port.namespace,"id:99999",1)):
                        lifecycle.append((name,port.lookup(ns,query,as_of,1)["rank"],[]))
                    # Revoking this source row must immediately hide the result even at the old requested date.
                    publish(authority,"site_east","sql","id:98",claim(None,3,3,active=False,field="descriptor"))
                    lifecycle.append(("uncaptured-tombstone",port.lookup(port.namespace,"id:98",1,1)["rank"],[]))
                    # Use a separate synthetic rollback of the test source before the next size starts.
                    authority.execute("DELETE FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND source_key='sql' AND entity_id='id:98' AND revision=3")
    groups=defaultdict(list)
    for row in raw:
        groups[row["panel"],row["scale"],row["family"]].append(row)
    metrics=[]
    for (panel,size,family),rows in groups.items():
        times=sorted(r["ms"] for r in rows)
        clusters=defaultdict(list)
        for r in rows:
            clusters[r["cluster"]].append(int(r["passed"])-int(r["lexical_rank"]==r["expected"]))
        # Use the signed evaluator's separate cluster-bootstrap receipt, produced on the same queries.
        metrics.append(dict(panel=panel,scale=size,family=family,n=len(rows),exact=sum(r["passed"] for r in rows),
                            p95_ms=times[math.ceil(.95*len(rows))-1],paired_cluster_deltas=clusters))
    (out/"observations.jsonl").write_bytes("".join(json.dumps(r)+"\n" for r in raw).encode())
    (out/"metrics.json").write_text(json.dumps(metrics,indent=2),encoding="utf8")
    (out/"lifecycle.json").write_text(json.dumps(lifecycle,indent=2),encoding="utf8")
    summary=dict(rows=len(raw),failures=sum(not r["passed"] for r in raw),source_counts=source_counts,
                 false_returns=sum(not r["positive"] and bool(r["observed"]) for r in raw),
                 max_family_p95=max(m["p95_ms"] for m in metrics),lifecycle=len(lifecycle),
                 actual_catalog="Real local PG+SQLite authorities; source working set and decoys. Vector index scales 1k/100k/1M.",
                 raw_sha256=sha256((out/"observations.jsonl").read_bytes()).hexdigest())
    (out/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf8")
    print(summary,flush=True)
    if (len(raw)!=2208 or summary["failures"] or summary["max_family_p95"]>500 or
            any(actual!=expected for _,actual,expected in lifecycle)):
        raise ValueError("Product panel did not meet the bounded protocol")


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
