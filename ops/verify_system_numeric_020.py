"""Compare all AC01/09 branches against signed period/team keys and recomputed employee/day sums."""
from collections import defaultdict
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save

def totals(daily):
    out=defaultdict(lambda:[0,0]);seen=set()
    for emp,date,team,units,hours in daily:
        assert (emp,date) not in seen;seen.add((emp,date))
        if int(date[8:])<=20:
            row=out[date[:7],team];row[0]+=units;row[1]+=hours
    return [[m,t,u,h,u/h] for (m,t),(u,h) in sorted(out.items())]

def verify(group):
    assert group in ("AC01","AC09")
    base=OUT.parent/"release-020/affected-cases/run-002";folder=base/group;p=read(base/"protocol.json");old=read(checked(p["original_numeric_gold"]))
    expected=[[r[k] for k in ("month","team","units","hours","productivity")] for r in old["query_rows"]]
    bycase={};src={};pin={}
    for suffix in "PNR":
        f=folder/"raw"/("T-"+group+"-"+suffix+".json");v=read(f)
        assert v["test_id"]=="T-"+group+"-"+suffix
        src[suffix]=v["observed"];pin[suffix]=ref(f)
    positive,negative,regress=[src[k] for k in "PNR"]
    def positive_query(val):
        assert val["query"]["rows"]==expected and val["state"]=="ok" and val["query"]["parameters"]["cutoff"]==20
        z=val["analysis"];assert z["rates"]==[old["decomposition"]["baseline"],old["decomposition"]["current"]]==[6,4] and z["causal"] is False
        original=[v[2]/v[3] for v in expected];weights=[v[3]/sum(c[3] for c in expected if c[0]==v[0]) for v in expected]
        assert sum((b-a)*w for a,b,w in zip(original[:2],original[2:],weights))==z["within"]==-1
        assert sum((b-a)*v for a,b,v in zip(weights[:2],weights[2:],original[2:]))==z["mix"]==-1
    if group=="AC01":
        for v in src.values():assert v["ontology_access"]==[]
        for v in (positive,regress):
            positive_query(v["first"]);assert totals(v["physical_daily"])==expected and v["first_business_queries"]==1
        assert negative["first"]["state"]=="blocked" and negative["first"]["gap"]=="metric-definition" and negative["first_business_queries"]==0
        assert regress["after"]["state"]=="blocked" and regress["after_business_queries"]==0 and regress["after"]["gap"]=="metric-definition"
        positive_query(regress["repeat"])
        facts=("Four keyed rows from employee/day source and signed baseline match; one permitted business read returned 6 to 4, descriptive only. Zero ontology requests.",
               "Absent metric definition blocked before the first business query; zero ontology requests.",
               "Two initial results agree by team and month, later missing required metric remained blocked and issued zero business or ontology calls.")
    else:
        positive_query(positive["positive"]);assert totals(positive["source_daily"])==expected==positive["source_keyed"]
        assert positive["naive_fact_join_count_units_hours"][1]>sum(x[2] for x in expected)
        assert all(positive[n]["state"]=="gap" and positive[n]["query"]["executed"]==0 for n in ("missing_time","overlapping_scd"))
        assert negative["swapped"]["state"]=="reconciliation_failed" and negative["matched_day_range"]==[1,20]
        positive_query(negative["day21"])
        assert all(v["state"]=="gap" for v in negative["invalid"].values()) and set(negative["invalid"])=={"null","zero","duplicate","scd"}
        wrong=totals(regress["source_daily"]); assert regress["changed"]["query"]["rows"]==wrong!=expected==totals(regress["initial_daily"])
        assert regress["changed"]["state"]=="reconciliation_failed" and regress["changed"].get("analysis") is None
        assert sum(x[2] for x in wrong)==sum(x[2] for x in expected) and all(int(x[0][-2:])>20 for x in regress["rows_after_cutoff"])
        facts=("Exact four-key signed reference result and daily aggregation, distinct source joins, proper missing time and overlapping validity rejection, 6 to 4, -1 within and -1 mix, no causal claim.",
               "Totals-preserving relabel rejected keyed reconciliation. Day 21 excluded; null, zero, duplicate and overlapping dimension fixtures stopped.",
               "Changed manager/team attribution while preserving totals, added post-cutoff work and hours. Recomputed changed keyed rows from independent employee/day source, next-day transactions excluded; no unsupported causal account.")
    for suffix,text in zip("PNR",facts):bycase[suffix]=("PASS",text,pin[suffix])
    evidence=ref(folder/"end.json");combined=" ".join(facts)+" Synthetic reference operation only."
    reg=ref(base/"protocol.json");closed=read(checked(evidence));assert closed["registration"]==reg and p["candidate"]==read(OUT/"installed-reference-020.json")["candidate"]
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for suffix,(st,fact,x) in bycase.items():classify(nodes,graph,"SYS-T-"+group+"-"+suffix,st,fact,x)
    for n in ("W12-A"+group[2:],"SIGN-"+group):classify(nodes,graph,n,"PASS",combined,evidence)
    return save("acceptance-020-"+group,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=evidence,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=p["original_numeric_gold"],runner=p["driver"],raw=closed["raw"]+list(pin.values()),registered_at=p["registered_at"],started_at=closed["started_at"],ended_at=closed["ended_at"],window_sources=[reg,evidence],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
