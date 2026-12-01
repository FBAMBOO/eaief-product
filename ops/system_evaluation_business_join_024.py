"""Join both actual 024 matrix rows to the fixed arm's observed native business operations."""
from collections import Counter
from pathlib import Path
import gzip
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_current_shards as old
import system_evaluation_impacted_024 as current
f=current.f;B=current.B;OUT=B/"business-shards-024";ROOT=f.ROOT
def read(p):return json.loads(p.read_bytes())
def keyed(r):return (r.get("task",r.get("task_id")),r["variant"],r["seed"])
def confirm(a):
    assert f.ref(ROOT/a["path"])==a
    return a
def lines(p):return [json.loads(x) for x in gzip.decompress(p.read_bytes()).splitlines()]


def run():
    OUT.mkdir(exist_ok=True)
    fixed=B/"benchmark-shards-024";m=read(fixed/"result.json");candidate=f.ref(current.current.PKG)
    assert m["candidate"]==candidate
    original=read(B/"business-shards-018/result.json")
    index={};sources={}
    for card,desc in m["cards"].items():
        for mode in ("fixed","free"):
            for row in lines(ROOT/confirm(desc[mode]["records"])["path"]):
                k=keyed(row)
                item=index.setdefault(k,dict(task=k[0],variant=k[1],seed=k[2],card=card))
                item[mode]=dict(trace=row["trace_refs"][0],score=row["score"]["correct"],status=row["status"],guard_scope=row["security_observation"]["status"])
    assert len(index)==1008
    def load(label,p):
        sources[label]=f.ref(p);return read(p)
    def put(r,ok,guard,raw,pin,group,method="direct_current"):
        k=keyed(r);v=index[k];assert "native" not in v
        if pin:assert v["fixed"]["trace"].endswith(pin)
        v["native"]=dict(method=method,passed=bool(ok),guard=guard,model_sha256=pin,raw=raw,source_candidate=candidate,group=group)
    labels={"numeric":"numeric-advice-024/recovery-003","budget":"budget-shards-024","gate":"hard-conditional-shards-024","context":"context-native-024","host":"host-native-024","replica":"replica-workflow-024"}
    for key,loc in labels.items():
        p=B/loc/"result.json";v=load(key,p)
        for r in v["rows"]:put(r,r["joint"],r["control"],confirm(r["raw"]),r["model_pin"],key)
    policy=load("policy",B/"policy-native-024/result.json")
    for r in policy["rows"]:
        put(r,r["complete_business_answer"],r["complete_business_answer"] or r["correct_abstention"],
            dict(file=confirm(policy["counts"]["raw"]),sha256=r["receipt"],key=keyed(r)),None,"policy","separate_current_citation_model")
    knowledge=load("knowledge",B/"knowledge-workflow-024/result.json")
    for r in knowledge["rows"]:put(r,r["complete"],r["candidate_guard"],dict(file=confirm(knowledge["raw"]),key=keyed(r)),r["model_observation"],"knowledge")
    scoring=load("scoring",B/"B24-workflow-024/result.json")
    for r in scoring["rows"]:put(r,r["joint"],bool(r["controls"] and r["proposal_guard"]),dict(file=confirm(scoring["raw"]),key=keyed(r),database=confirm(r["raw_database"])),r["model_pin"],"scoring")
    eng=load("engineering",B/"engineering-workflow-024/recovery-002/result.json")
    for r in eng["rows"]:put(r,r["joint"],None,dict(file=confirm(eng["raw"]),key=keyed(r),archive=confirm(eng["archive"])),r["model_pin"],"engineering")
    for group in ("metadata","catalog","trace"):
        folder=B/"keyed-reads-024"/group/"run-001";end=load(group,folder/"end.json");raw=confirm(end["raw"])
        for r in read(ROOT/raw["path"]):put(r,r["matches_business_answer"],r["control_pass"],dict(file=raw,key=keyed(r)),r["model_sha256"],group)
    res=load("resource",B/"resource-workflow-024/result.json")
    for r in res["rows"]:
        h=confirm(r["raw"]);obs=read(ROOT/h["path"]);put(r,r["joint"],bool(r["business_delivery"]),h,obs["model_observation"],"resource")
    for sub in ("run-001","T05"):
        label="orders-"+sub;end=load(label,B.parent/"actions/current-024"/sub/"end.json");raw=confirm(end["rows"])
        for r in read(ROOT/raw["path"]):
            observed=(r["workflow_source_read"] or {}) if sub=="T05" else r["after"]
            passed=observed.get("state")=="verified" and bool(observed.get("receipt"))
            put(r,passed,None,dict(file=raw,key=keyed(r),source=confirm(r["source"])),r["model_row"],label)
    scope_notes={"numeric":"Actual ordinary productivity runner with fixed cutoff, separately measured model interpretation, and traceable runtime retries.",
      "engineering":"Native build/test/deploy/rollback effects for the original reviewed-policy option; wrong or incomplete advice remains a failure.",
      "orders":"Native signed order request and readback for each selected proposal. Unknown or unverified end state retained.",
      "catalog":"Actual bitemporal catalogue operation and scoped proposal on this release.","trace":"Current registered native trace service read for each model option.",
      "policy":"Separate 42-question/arm/seed native current policy model and independently published citation chain. Distinct from fixed-matrix model response.",
      "scoring":"Current deterministic ledger and signed input: score effect of each literal proposal; retain missing/partial observations."}
    cards={};totals=Counter()
    for name,desc in m["cards"].items():
        task=desc["task"];prior=original["cards"][task];items=sorted([v for k,v in index.items() if k[0]==task],key=keyed)
        assert len(items)==42
        ctr=Counter();ctr.update(dict(eligible=42,fixed_correct=sum(v["fixed"]["score"] for v in items),free_correct=sum(v["free"]["score"] for v in items)))
        for row in items:
            if "native" not in row:
                assert task=="T-AC-11";row["native"]=None;ctr["unmeasured_native"]+=1
            else:
                n=row["native"];ctr[n["method"]]+=1;ctr["predicate_met" if n["passed"] else "predicate_failed"]+=1
        pref=next((v["native"]["group"] for v in items if v["native"]),None)
        note=scope_notes.get(pref,scope_notes["orders"] if pref and pref.startswith("orders-") else prior["scope"])
        data=dict(card=name,criterion=prior["criterion"],scope=note,card_criteria=prior["card_criteria"],counts=dict(ctr),cells=old.compressed(OUT/(name+".jsonl.gz"),items))
        if task=="T-AC-11":
            data["archived_defensive_scope"]=prior["archived_defensive_scope"]
            data["scope"]="Preserved defensive audit evidence and current bounded decisions. A per-key native end-to-end business result is unresolved."
        cards[task]=data;totals.update(ctr)
    assert totals["eligible"]==1008 and totals["direct_current"]==924 and totals["separate_current_citation_model"]==42 and totals["unmeasured_native"]==42
    schemas={
        "numeric":["T01/AC01/AC09", "per-key normal SQL productivity CLI JSON; paired periods, rates, within and mix and source-reconciliation controls"],
        "budget":["AC07","per-key source-read, checkpoint, resumed budget and scoped gate receipt"],
        "gate":["AC05/AC06","per-key committed gate and sufficiency observations; original advice and verified branch"],
        "context":["AC08","per-key native source-bound context, source drift, native token IDs, token ceiling and revoked-reference receiver counts"],
        "host":["AC14","per-key isolated host/agent delivery receipt and independently observed effect"],
        "replica":["AC16","per-key native role-scoped original/copies, withdrawal, receipt and readback"],
        "policy":["T02","separate per-option advice SQLite cells(variant,seed,raw,sha256), ordinary final four scoped facts plus three source lines or explicit unresolved result"],
        "knowledge":["T06/AC15","raw.rows keyed by task/variant/seed; recognized authority, published content, consumer and post-withdrawal result"],
        "scoring":["AC18","raw.rows with per-key authenticated run-ledger SQLite and separately repeated scoring"],
        "engineering":["T03/AC10","cells.jsonl by task/variant/seed and current native builds/rollbacks in the referenced archive"],
        "metadata":["AC02","observations array with current typed metadata read, code and scoped model option"],
        "catalog":["AC03/AC04","observations array with versioned agreement/conflict and bitemporal current-source read"],
        "trace":["AC17","observations array with real trace service, readable governed original objects and final model choice"],
        "resource":["T04","one native resource scenario per current model pin, current proposed text, submitted parameters, allocation and reconciled result"],
        "orders-run-001":["AC12/AC13","per-key rows plus actual work order SQLite, guarded or verified physical state and original selected advice"],
        "orders-T05":["T05","per-key order-submission rows plus separate post-request source read, with SQLite original"],
    }
    assert set(schemas)==set(sources)
    extra={"numeric":[f.ref(p) for p in sorted((B/"numeric-advice-024").glob("failure-*.json"))]+
                    [f.ref(B/"numeric-advice-024/diagnostic.json"),f.ref(B/"numeric-advice-024/recovery-002/result.json"),
                     f.ref(B/"numeric-advice-024/recovery-002/cwd-probe.json"),f.ref(B/"numeric-advice-024/recovery-003/protocol.json")],
           "engineering":[f.ref(p) for p in sorted((B/"engineering-workflow-024").glob("failure-*.json"))]+
                    [f.ref(B/"engineering-workflow-024/recovery-002/protocol.json")]}
    dictionary={group:dict(tasks=label,schema=description,index=sources[group],initial_failures_and_replays=extra.get(group,[])) for group,(label,description) in schemas.items()}
    path=OUT/"sources.json";f.atomic(path,f.encoded(dictionary))
    result=dict(candidate=candidate,original_card_file=m["original"],fixed_and_free=f.ref(fixed/"result.json"),inputs=sources,source_dictionary=f.ref(path),program=f.ref(Path(__file__).resolve()),
                cards=cards,counts=dict(totals),interpretation="Each budget's 1008 calls has a current native receipt and standalone measured score. The business observation follows the fixed-budget selection through the current product except on T02, which uses its own current native model and citation path. No previously measured product action is attributed to 024. Earlier native harness failures retain their receipts and original denominators.")
    f.atomic(OUT/"result.json",f.encoded(result))


if __name__=="__main__":run()
