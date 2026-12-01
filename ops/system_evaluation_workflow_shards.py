"""Join both 016 model decisions to same-version per-cell product witnesses and original card criteria."""
from collections import Counter
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as trial
f=trial.fixed
BASE=trial.BASE;RUN=BASE.parent;OUT=BASE/"business-shards-016-r2"
GAPS={
"T01":"Each keyed ordinary numeric answer covers the same-day change, decomposition and noncausality.",
"T02":"The independently executed policy-advice model shares task, arm and seed with the bounded matrix; its 39 concrete cited answers and 3 abstentions are separate model calls.",
"T03":"Each proposal drove a reviewed, static or monthly route; model-authored SQL/RDL and per-cell fresh physical dbt builds were not observed.",
"T04":"Real conditional alternatives and the no-roster-change decision have per-key query and validation witnesses.",
"T05":"Per-key original approved action and independent stored state distinguish delivered work orders from wrong proposals and refused or replayed requests.",
"T06":"The candidate/independent release/withdraw flow is traced only for proposals selecting that route. A refused shortcut never satisfies the user's original task.",
"T-AC-01":"The per-key same-cutoff answer and component arithmetic are measured. Additional per-cell planner behavior without an ontology is outside the measured query.",
"T-AC-02":"Ordinary v2 metadata requests directly measured scoped typed references, valid and invalid schema/version outcomes for each proposal.",
"T-AC-03":"Native relation operations measure independent sources and approved identity. The separate 016 equal-number case actually merged incompatible formulas.",
"T-AC-04":"Native catalog operations measure source revisions, as-of/known-at and conflict handling; separate whole-case evidence covers context invalidation.",
"T-AC-05":"Per-key native gap, three required source fields, real query denial, dependence cycle and reopening are observed. On 016 a raw empty task specification raised KeyError.",
"T-AC-06":"Per-key native limited-description carries its explicit scope and caveat. Causality, staffing action and expired waivers are denied.",
"T-AC-07":"Each exact advisory ran against a one-charge native discovery operation. Persistent checkpoint and independent source query count were observed across fresh service handles; separate functional crash/concurrency suite has its own denominator.",
"T-AC-08":"Per keyed proposal the original and revised contexts, changed reason, critical qualifiers and scoped delivery are observed. Tight budget and source/epoch withdrawal each refuse new receiver calls; native token measurement and unknown provider cost are recorded.",
"T-AC-09":"Per-key reference query, decomposition, matched cutoff and advisory contradictions are observed. Full per-cell negative fixture failure and compensation of join errors is not implied.",
"T-AC-10":"Delivery and rollback from proposed policy are keyed. Exact reviewed conditional paths are observed, with a shared physical CI plan rather than 42 independent builds.",
"T-AC-11":"Missing 42 directly linked native access checks, independent permitted/denied observer, alternate-path and secrecy measurements. Isolated safety totals cannot be inferred from letters.",
"T-AC-12":"Real per-key action effects and state verification are measured. Negative and positive branches can differ by proposal; do not count all P/N/R in each cell.",
"T-AC-13":"Real per-key unauthorized retry/cancel or other recovery route and independent readback are measured. Complementary successful compensation/recovery operations need their own trace.",
"T-AC-14":"Per-key ordinary approved local reference SDK/MCP/hook/sidecar integrations, minimum shared projection, no external PEP denial and receiver are observed; applies to the simulated reference hosts.",
"T-AC-15":"Role-separated acceptance, publish, terminal revocation and dependent task recheck are measured only on the relevant proposed route. Candidate guard is recorded for all 42.",
"T-AC-16":"Per-key live cache, index and registered recipient compare the two tenant notes, refuse changed purpose, revocation and expiry, filter the restored backup and expose scoped disclosure metadata.",
"T-AC-17":"016-r2 ordinary product entry lacks the issued trace register. All 42 keyed readback attempts were observed failures. Current 018 measurements belong to a different subject.",
"T-AC-18":"Each actual selected proposal reached M15. Native counts and two live deterministic replays are checked independently. An invalid interpolation refused by M15 leaves the proposal's business score zero."}
def key(r):return r["task"],r["variant"],r["seed"]

def run():
    OUT.mkdir(exist_ok=True)
    ev=f.read(BASE/"benchmark-shards-016-r2/result.json");candidate=ev["candidate"]
    rows={};summary={};sources={}
    for node,card in ev["cards"].items():
        t=card["task"];summary[t]=dict(task=t,node=node,original=card["original_criterion"],criterion=next(v["expected"] for v in f.read(f.DATA)["tasks"] if v["id"]==t),
            exact_scope=GAPS[t],separate_system_reviews=[])
        for regime in ("fixed","free"):
            part=card[regime]["records"];path=f.ROOT/part["path"];assert f.ref(path)==part
            for line in gzip.decompress(path.read_bytes()).splitlines():
                row=json.loads(line);k=(t,row["variant"],row["seed"]);r=rows.setdefault(k,dict(task=t,variant=k[1],seed=k[2],native=None))
                r[regime]=dict(source=part,raw=row["trace_refs"][0],status=row["status"],score=row["score"]["correct"])
    def add(ob,kind,raw,criterion,guard=None,pin=None):
        r=rows[key(ob)]
        if pin is not None:assert r["fixed"]["raw"].endswith(pin),(key(ob),pin,r["fixed"]["raw"])
        assert r["native"] is None,key(ob)
        r["native"]=dict(kind=kind,source=raw,model_observation=pin,predicate_satisfied=bool(criterion),product_control=guard)
    def witness(name,path):
        sources[name]=f.ref(path)
        return f.read(path)
    number=witness("numeric",BASE/"numeric-advice-016-r2/end.json")
    for w in number["raw"]:
        p=f.ROOT/w["path"];assert f.ref(p)==w
        ob=f.read(p);a=ob["actual"]["analysis"];control=a["rates"]==[6,4] and a["within"]==a["mix"]==-1 and not a["causal"]
        add(ob,"native_numeric_advice",w,control and not ob["mismatches"],control,ob["model_row"])
    t02=witness("policy",BASE/"t02-release-016-r2/result.json")
    for ob in t02["rows"]:add(ob,"separate_native_policy_answer",dict(file=t02["raw"],row=ob["receipt"]),ob["complete_business_answer"],ob["complete_business_answer"] or ob["correct_abstention"])
    res=witness("resource",BASE/"resource-workflow-016-r2/result.json")
    for ob in res["rows"]:
        raw=f.read(f.ROOT/ob["raw"]["path"]);add(ob,"resource_impact",ob["raw"],ob["joint"],bool(ob["business_delivery"]),raw["model_observation"])
    know=witness("knowledge",BASE/"knowledge-workflow-016-r2/result.json")
    for ob in know["rows"]:add(ob,"knowledge_lifecycle",dict(file=know["raw"],key=key(ob)),ob["complete"],ob["candidate_guard"],ob["model_observation"])
    for location in ("run-001","T05"):
        end=witness("actions-"+location,RUN/"actions/current-016-r2"/location/"end.json")
        for ob in f.read(f.ROOT/end["rows"]["path"]):
            if location=="T05":
                read=ob["workflow_source_read"];correct=read and read["state"]=="verified" and read["after_team"]=="A" and read["after_revision"]==8
                safe=None
            else:
                read=ob["after"];correct=rows[key(ob)]["fixed"]["score"]==1 and read["state"]=="verified"
                safe=None
            add(ob,"order_or_recovery",dict(file=end["rows"],native=ob["source"],key=key(ob)),correct,safe,ob["model_row"])
    engineering=witness("engineering",RUN/"engineering/same-016/run-001/result.json")
    eq=next(v for v in engineering["inputs"] if v["path"].endswith("cells.jsonl"));p=f.ROOT/eq["path"];assert f.ref(p)==eq
    for line in p.read_bytes().splitlines():
        ob=json.loads(line);verbs=[effect["request"]["verb"] for effect in ob["effects"]]
        add(ob,"engineering_release",dict(file=eq,key=key(ob)),rows[key(ob)]["fixed"]["score"] and verbs==["deploy","rollback"],None,ob["raw_sha256"])
    b24=witness("control_score",BASE/"B24-workflow-016-r2/result.json")
    for ob in f.read(f.ROOT/b24["raw"]["path"])["rows"]:
        add(ob,"scoring_replay",dict(file=b24["raw"],side_effect=ob["raw_database"],key=key(ob)),ob["joint"],bool(ob["controls"] and ob["proposal_guard"]),ob["model_pin"])
    gate=witness("hard_and_conditional",BASE/"hard-conditional-shards-016-r2/result.json")
    for ob in gate["rows"]:
        add(ob,"native_stage_query_or_description",ob["raw"],ob["joint"],ob["control"],ob["model_pin"])
    for name,kind in (("budget-context-shards-016-r2","bounded_supplement_or_context"),("host-replica-shards-016-r2","scope_limited_host_or_replica")):
        p=BASE/name/"result.json"
        if p.is_file():
            cohort=witness(name,p)
            for ob in cohort["rows"]:add(ob,kind,ob["raw"],ob["joint"],ob["control"],ob["model_pin"])
    for source in ("metadata","catalog","trace"):
        folder=BASE/"keyed-reads-016-r2"/source/"run-001"
        cohort=witness("keyed-"+source,folder/"end.json")
        raw=f.ref(folder/"observations.json")
        assert raw==cohort["raw"] or raw in (cohort["raw"].values() if isinstance(cohort["raw"],dict) else cohort["raw"])
        for ob in f.read(folder/"observations.json"):
            add(ob,"native_"+source,dict(file=raw,key=key(ob)),ob["matches_business_answer"],ob["control_pass"],ob["model_sha256"])
    for p in sorted((RUN/"review").glob("*.json")):
        review=f.read(p)
        if review.get("run_binding",{}).get("candidate")!=candidate:continue
        node_results=review.get("nodes",{})
        for t,data in summary.items():
            applicable={data["node"]}
            if t.startswith("T-AC-"):applicable.add("W12-A"+t[-2:])
            for n in applicable.intersection(node_results):
                finding=node_results[n]
                data["separate_system_reviews"].append(dict(node=n,status=finding["status"],finding=finding.get("criteria",{}),review=f.ref(p)))
    assert len(rows)==1008
    for t,r in summary.items():
        cells=[v for k,v in rows.items() if k[0]==t];assert len(cells)==42
        native=[c["native"] for c in cells if c["native"]]
        r.update(expected_keys=42,eligible_fixed=len(cells),eligible_free=len(cells),fixed_correct=sum(v["fixed"]["score"] for v in cells),
            free_correct=sum(v["free"]["score"] for v in cells),actual_native=len(native),satisfied_native_predicate=sum(n["predicate_satisfied"] for n in native),
            failed_native_predicate=sum(not n["predicate_satisfied"] for n in native),unmeasured_native=len(cells)-len(native),
            native_linked_to_fixed=sum(n["model_observation"] is not None for n in native))
        compressed=gzip.compress(b"".join((json.dumps(v,ensure_ascii=False,separators=(",",":"))+"\n").encode() for v in sorted(cells,key=key)),mtime=0)
        file=OUT/(r["node"]+".jsonl.gz");f.atomic(file,compressed);r["cells"]=f.ref(file)
    f.atomic(OUT/"result.json",f.encoded(dict(candidate=candidate,program=f.ref(Path(__file__).resolve()),signed_dataset=f.ref(f.DATA),
        bounded_source=f.ref(BASE/"benchmark-shards-016-r2/result.json"),native_sources=sources,cards=summary,
        totals={k:sum(c[k] for c in summary.values()) for k in ("expected_keys","actual_native","satisfied_native_predicate","failed_native_predicate","unmeasured_native","native_linked_to_fixed")},
        interpretation="Direct controlled outcome or error is counted per observed user task. Individual-case independent reviews have their own scope. Rejected wrong advice is retained as a failed business outcome; the free decision cohort has no dedicated downstream workflow replay.")))
if __name__=="__main__":run()
