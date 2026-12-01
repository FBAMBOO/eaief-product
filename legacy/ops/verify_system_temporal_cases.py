"""Check temporal boundaries, read-only source digests and source-local offsets on either sealed build."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save

def verify(release):
    assert release in ("016","018")
    base=OUT.parent/("acceptance" if release=="016" else "release-018/cards/run-001")
    d=base/"temporal-replay";epoch=base/"epochs"
    if release=="016":d=d/"run-001";epoch=epoch/"run-001"
    end=ref(d/"end.json");e=read(checked(end));reg=e["registration"];p=read(checked(reg));r=read(d/"native.json")
    native={(s,v,o):h for s,v,o,h in r["durable_source_versions"]}
    assert set(native)=={(s,i,i) for s in ("sql","file") for i in (1,2)} and len(set(native.values()))==4
    for name,vals in (("sql",(11,13)),("file",(21,24))):
        x=r["cases"][name];first,last,pinned=x["before"],x["after"],x["frozen"]
        assert (first["value"],last["value"])==vals and (first["known"],last["known"])==(1,12)
        for i,v in enumerate((first,last),1):
            assert v["status"]=="fact" and v["valid_from"]==1 and v["valid_until"]==10 and v["version"]==i
            assert v["evidence"]["sha256"]==native[name,i,i]
        assert all(first[k]==pinned[k] for k in first if k!="snapshot") and x["edge"]["status"]=="unavailable"
        assert x["early"]["watermark"]==1 and x["replay"]["watermark"]==2 and x["unknown"]=="Unusable lifecycle or time interval"
    history=ref(epoch/"raw/checks.json");epochs=read(checked(history));v={x["case"]:x["actual"] for x in epochs}
    assert v["two explicitly open intervals"]==["conflict",2] and v["before-correction"]==v["pinned-view"] and v["at-correction"]!=v["pinned-view"]
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    finding="Two independent source ledgers retained their version-1 and version-2 digests. Late corrections affected the subsequent known-at, prior snapshots remained stable, both half-open endpoints expired, explicit open intervals conflicted and unknown bounds were rejected. A fresh handle captured 2 again without a duplicate version. The standalone run did not collect physically out-of-order arrival or a source recovery with a missing earlier offset."
    classify(nodes,graph,"W12-F12","PARTIAL",finding,ref(d/"native.json"))
    data=p["dataset"] if release=="016" else read(checked(p["groups"]["temporal-replay"]))["dataset"]
    runner=p["runner"] if release=="016" else p["driver"]
    return save("temporal-replay-"+release,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=data,runner=runner,raw=e["raw"]+[history],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Local PostgreSQL, independent SQL/file synthetic source and immutable pinned views.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
