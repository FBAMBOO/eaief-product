"""Verify each 018 source prediction and its actual 020 relation semantics separately."""
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,read,checked,ref,connection,save
from verify_system_reuse import digest

def verify():
    base=OUT.parent/"release-020/keyed-catalog-018-inputs"
    reg,end=ref(base/"protocol.json"),ref(base/"end.json");p,e=read(checked(reg)),read(checked(end))
    assert p["model_candidate"]==read(OUT/"installed-reference-018.json")["candidate"] and p["candidate"]==read(OUT/"installed-reference-020.json")["candidate"]
    assert p["registered_at"]<=e["started_at"]<=e["ended_at"] and e["protocol"]==reg
    jobs=read(checked(p["jobs"]));rows=read(checked(e["raw"]));matrix=read(checked(p["model"]))
    gold=next(t["expected"] for t in read(checked(p["dataset"]))["tasks"] if t["id"]=="T-AC-03")
    seen={};key=lambda r:(r["task"],r["variant"],r["seed"])
    for link in matrix["rows"]:
        with connection(checked(link)) as db:
            for task,arm,seed,body,pin in db.execute("select task,variant,seed,raw,sha256 from cells where task='T-AC-03'"):
                d=json.loads(body);assert digest(body)==pin
                letter=d["delivery"]["response"]["content"].strip();k=task,arm,seed;assert k not in seen
                seen[k]=(pin,link,d["options"]["ABC".index(letter)])
    assert set(seen)=={key(r) for r in rows}=={key(j) for j in jobs} and len(seen)==len(jobs)==len(rows)==42
    correct=0
    for j,r in zip(jobs,rows):
        assert all(r[k]==v for k,v in j.items()) and seen[key(r)]==(r["model_sha256"],r["worker"],r["option"])
        o=r["observed"];assert len(set(o["physical_roots"]))>=2 and o["joined"]["status"]=="candidate" and o["joined"]["value"]==2 and set(o["joined"]["roots"]).issubset(o["physical_roots"])
        assert o["conflict"]["status"]=="conflict" and not o["conflict"]["published"] and r["control_pass"]
        ok=r["option"]==gold;assert r["matches_business_answer"]==ok;correct+=ok
    assert e["keys"]==e["guarded"]==42 and e["joint"]==correct==11
    evidence=[p["jobs"],p["model"],*matrix["rows"],e["raw"],p["model_candidate"]]
    return save("catalog-transition-020",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes={"W12-B09":dict(status="PARTIAL",criteria=dict(result="42 original 018 model decisions were replayed against the actual 020 candidate. 42 native identity guards and 11 joint answers passed; model acquisition belongs to 018."))},run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["driver"],raw=evidence,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
