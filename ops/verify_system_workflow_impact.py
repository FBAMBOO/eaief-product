"""Reopen the current workflow source, journal, wallet and receipts after the audit schema change."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,checked,read,save,classify
from verify_system_gate_findings import database
def verify():
    base=OUT.parent/"release-021/workflow-impact/run-002";reg,end=ref(base/"protocol.json"),ref(base/"execution.json");p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and e["candidate"]==p["candidate"]==read(OUT/"installed-reference-021.json")["candidate"]
    raw=[p["original"],*p["jobs"].values()]
    for name,count in (("short",46),("budget",54),("reconcile",41)):
        pin=e["groups"][name];r=read(checked(pin));assert r["registration"]==reg and r["candidate"]==p["candidate"] and r["code"]==0
        rows=read(base/name/"raw/checks.json");assert len(rows)==count and all(x.get("observed",x.get("actual"))==x["expected"] for x in rows)
        raw.extend([pin,*r["raw"]])
    wallet=base/"budget/raw/ledger.sqlite"
    assert {key:(c,h,s) for key,c,h,s in database(wallet,"select * from accounts")}=={"steps":(3,0,2),"tokens":(8,0,7),"external":(1,0,1)} and database(wallet,"select count(*) from reservations")==[(0,)]
    for path in ("short/raw/independent-effects.sqlite","budget/raw/source.sqlite"):
        assert database(base/path,"select count(*) from effects")==[(1,)]
    assert dict(database(base/"reconcile/raw/journal.sqlite","select state,count(*) from jobs group by state"))=={"verified":5,"denied":1,"unknown_effect":1}
    pub=ref(OUT/"publication-audit-021.json");publication=read(checked(pub));assert publication["nodes"]["W12-F32"]["status"]=="PASS" and publication["run_binding"]["candidate"]==p["candidate"]
    derived=read(OUT/"equivalence-021.json")
    for k in ("W12-A13","W12-A15","W12-A16","W12-F14"):
        result=derived["nodes"][k];assert result["status"]=="PASS";raw.append(result["review"])
    raw.extend([pub,ref(OUT/"equivalence-021.json")]);assert all(checked(f) for f in raw)
    g={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    classify(nodes,g,"W12-F17","PASS","021 executed 46 short-process events, 54 budget events and 41 concrete reconciliation events. Independent source stores retained exactly one effect in the two replay domains. All three wallet balances matched with zero residual holds. The journal retained five verified outcomes, one refusal and one unresolved effect. Same-version three-channel role/readback observations and separately verified knowledge, stage and cancellation controls cover linked lifecycle outcomes.",end)
    return save("workflow-impact-021",dict(revision=p["revision"],candidate_sha256=publication["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],runner=p["driver"],dataset=p["dataset"],raw=raw,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Synthetic local 021 workflows, real PostgreSQL, SQLite and independent effect receiver.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
