"""Score a precommitted numbered-catalog board against the actual M02/M03 and product search ports."""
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
from eaief.retrieval.bounded import BoundedRetrieval,parser
from source_fixture import claim,provision,publish


def run(inputs,pg,vector,model,board,out):
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    raw=board.read_bytes()
    commit=json.loads((ROOT/"evidence/W06-T01/independent-platform-001/precommit.json").read_bytes())
    assert sha256(raw).hexdigest()==commit["board_sha256"]
    rows=[json.loads(x) for x in raw.splitlines()]
    observations=[]
    latency=defaultdict(list)
    keys={"A-public":("site_east","sql"),"A-both":("site_east","file"),"B-public":("site_west","sql"),"B-both":("site_west","file")}
    with provision(ROOT,inputs,pg,out,mappings={"principal":"principal","descriptor":"descriptor"}) as (clients,authority,reader,_):
        catalogs={}
        for principal,(tenant,source) in keys.items():
            registry,store,refs=clients[tenant]
            catalog=Catalog(store,registry,refs[source]);catalogs[principal]=catalog
            ns=tenant+"/"+source
            publish(authority,tenant,source,"retrieval-grant",claim(dict(principal=principal,namespace=ns,profile="E3-P05-v8"),1,0,end=2**40,field="principal"))
            catalog.capture("retrieval-grant",1)
            # Build from all query IDs in the test board; the target catalog receives the complete surface
            # including unrelated/withdrawn IDs so that correct denial cannot result from missing setup.
            import re
            identifiers={int(re.search(r"id:(\d+)",r["query"],re.I).group(1)) for r in rows}
            for identifier in sorted(identifiers):
                entity="id:"+str(identifier)
                publish(authority,tenant,source,entity,claim({"entry":identifier},2,0,end=2**40,field="descriptor"))
                catalog.capture(entity,2)
        registry,store,refs=clients["site_east"]
        catalogs["unassigned"]=Catalog(store,registry,refs["api"])
        for size in (1000,100000,1000000):
            with parser(vector,inputs,model,size) as search:
                ports={p:BoundedRetrieval(cat,search) for p,cat in catalogs.items()}
                for item in rows:
                    if item["scale"]!=size:continue
                    port=ports[item["principal"]]
                    start=perf_counter()
                    answer=port.lookup(port.namespace,item["query"],1,1)
                    ms=(perf_counter()-start)*1000
                    source_digests=[]
                    if item["principal"] in keys:
                        tenant,source=keys[item["principal"]]
                        for identifier in item["expected"]:
                            row=reader.execute("""SELECT source_digest FROM eaief_catalog.source_evidence WHERE tenant=%s AND source_key=%s
                              AND entity_id=%s AND revision=2 AND authorized AND attested""",(tenant,source,"id:"+str(identifier))).fetchone()
                            source_digests.append(row[0] if row else None)
                    returned=[v["evidence"]["sha256"] for v in answer["items"]]
                    passed=(answer["rank"]==item["expected"] and returned==source_digests and
                            answer["status"]==("ok" if item["expected"] else "clarify"))
                    observations.append(dict(key=item["key"],stratum=item["stratum"],expected=item["expected"],actual=answer,
                                             independently_queried_pg_digests=source_digests,ms=ms,passed=passed))
                    latency[size].append(ms)
    (out/"raw.jsonl").write_bytes("".join(json.dumps(x)+"\n" for x in observations).encode())
    result=dict(checks=len(observations),passed=sum(x["passed"] for x in observations),
                failures=[x["key"] for x in observations if not x["passed"]],
                p95_ms_by_scale={k:sorted(v)[math.ceil(len(v)*.95)-1] for k,v in latency.items()})
    (out/"summary.json").write_bytes((json.dumps(result,indent=2)+"\n").encode());print(result)


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
