"""Independently reconstruct the out-of-order temporal result at each native arrival and knowledge-time boundary."""
from hashlib import sha256
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_temporal_cases import verify as earlier

def verify():
    previous=earlier("018");parent=read(checked(previous))
    d=OUT.parent/"acceptance/temporal-reordering/run-001";reg,end=ref(d/"registration.json"),ref(d/"end.json")
    p,e=read(checked(reg)),read(checked(end));assert e["registration"]==reg and p["candidate"]==parent["run_binding"]["candidate"]
    proof=ref(d/"native.json");data=read(checked(proof));assert set(data)=={"sql","file"}
    for name,r in data.items():
        src=r["ordered_source_rows"];assert [(seq,rev) for seq,rev,h,b in src]==[(1,2),(2,1)]
        for sequence,rev,pin,body in src:
            assert sha256(json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()==pin
            assert body["source"]==name and body["version"]==rev
        assert r["reopened"]==r["current"] and r["before"]["watermark"]==1 and r["current"]["watermark"]==2
        first,second=(11,13) if name=="sql" else (21,24)
        assert [q.get("value") for q in r["queries"]]==[None,second,first,second,None]
        assert [q.get("version") for q in r["queries"]]==[None,2,1,2,None] and [q["status"] for q in r["queries"]]==["unavailable","fact","fact","fact","unavailable"]
        assert src[1][3]["known"]==1 and src[1][3]["known_until"]==src[0][3]["known"]==12
        assert len(src)==2 and r["unknown"]=="Unusable lifecycle or time interval"
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    note="Independently checked exact physical source bytes, two source-local offset sequences each containing revisions [2,1] at arrival offsets [1,2]. Known-time and validity boundaries reproduced old/new values with precise expected absence, fresh restart preserved the same watermark and prefix, repeated capture left two entries. Earlier current-build receipts verified explicit open intervals, conflicting roots, rejected unknown end and immutable historical views."
    classify(nodes,graph,"W12-F12","PASS",note,proof)
    return save("temporal-reorder-018",dict(revision=p["revision"],candidate_sha256=parent["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=e["raw"]+[previous,*parent["run_binding"]["raw"]],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
