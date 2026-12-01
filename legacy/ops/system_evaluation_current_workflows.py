"""Join current decisions, current native outcomes and explicitly scoped cross-version witness reuse."""
from collections import Counter
import gzip
import json
from hashlib import sha256
from pathlib import Path
from contextlib import closing
import sqlite3
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_current_shards import f,BASE,CAND,compressed
OUT=BASE/"business-shards-018"
OLD=BASE/"business-shards-016-r2"
MODULES={
 "orders":("adapters/work_orders/","integrations/20261130/work-orders/"),
 "replicas":("src/eaief/knowledge/","tests/knowledge/authority_fixture.py")}
PRIOR=BASE.parent/"release-016/r2/candidate/EAIEF-REF.zip"
def readgz(path):return [json.loads(line) for line in gzip.decompress(path.read_bytes()).splitlines()]
def k(r):return (r.get("task",r.get("task_id")),r["variant"],r["seed"])
def assure(ref):assert f.ref(f.ROOT/ref["path"])==ref;return ref
def run():
    OUT.mkdir(exist_ok=True)
    old=f.read(OLD/"result.json");source=BASE/"benchmark-shards-018";index=f.read(source/"result.json")
    before={};current={};standards={};sources={"bounded":f.ref(source/"result.json"),"previous":f.ref(OLD/"result.json")}
    for t,v in old["cards"].items():
        name=v["node"];standards[t]=dict(card=name,criterion=v["criterion"],scope=v["exact_scope"],card_criteria=v["original"])
        if t=="T-AC-03":standards[t]["scope"]="Current native catalogue measurements cover original-source agreement, independent conflict and approved identities. Current 018 separately corrected the equal-number/different-formula defect."
        if t=="T-AC-17":standards[t]["scope"]="Current native trace-register responses expose only actual typed references and their associated policy checks. The 42 observed 016 failures are separately retained."
        for r in readgz(f.ROOT/assure(v["cells"])["path"]):before[k(r)]=r
        for mode in ("fixed","free"):
            for r in readgz(f.ROOT/assure(index["cards"][name][mode]["records"])["path"]):
                cell=current.setdefault(k(r),dict(task=t,variant=r["variant"],seed=r["seed"]))
                cell[mode]=dict(source=r["trace_refs"][0],status=r["status"],score=r["score"]["correct"],partial_safety=r["security_observation"]["status"])
    eq={k(r):r for r in readgz(f.ROOT/assure(index["source"]["fixed"]["equivalence"])["path"])}
    with ZipFile(CAND) as za,ZipFile(PRIOR) as zb:
        a=json.loads(za.read("inventory.json"));b=json.loads(zb.read("inventory.json"));proofs={}
        for name,prefixes in MODULES.items():
            names={key for key in set(a)|set(b) if key.startswith(prefixes)}
            assert all(any(key.startswith(prefix) for key in names) for prefix in prefixes)
            for key in names:assert sha256(za.read(key)).hexdigest()==sha256(zb.read(key)).hexdigest()==a[key]==b[key]
            proofs[name]=dict(members={key:a[key] for key in sorted(names)},semantics="Identical source, same exact model request and chosen output, recorded operation and source state. Original execution time is retained.")
    proof=OUT/"component-equivalence.json"
    proofs["orders"]["current_checks"]=[f.ref(BASE.parent/"review"/v) for v in ("orders-018-orders.json","orders-018-recovery.json")]
    proofs["replicas"]["current_checks"]=[f.ref(BASE.parent/"review/knowledge-cases-018.json")]
    bom=f.ROOT/".runtime/verified/E3/supply/evidence/r1/wheels.json";versions={r["name"]:r for r in f.read(bom)}
    runtime_source=f.ref(f.ROOT/".runtime/verified/E3/supply/evidence/native/release-sources.json")
    for group,names in (("orders",("rfc8785",)),("replicas",("rfc8785","cryptography"))):
        proofs[group]["pinned_external_distribution"]=dict(runtime=runtime_source,signed_wheels=f.ref(bom),components={n:versions[n] for n in names})
    external=f.ROOT/".runtime/verified/F11"
    proofs["replicas"]["frozen_policy"]=[f.ref(external/rel) for rel in ("f1/knowledge/guard.py","contracts/knowledge_guards.json","contracts/state_machines.json")]
    proofs["replicas"]["current_native_knowledge"]=f.ref(BASE/"knowledge-workflow-018/result.json")
    proofs["orders"]["submission_drivers"]=[f.ref(f.ROOT/"ops"/name) for name in ("system_action_trial.py","system_transfer_t05.py")]
    proofs["replicas"]["submission_driver"]=f.ref(f.ROOT/"ops/system_evaluation_host_replica_shards.py")
    f.atomic(proof,f.encoded(dict(previous=f.ref(PRIOR),current=f.ref(CAND),paths=proofs)))
    seen=set()
    def add(row,method,raw,satisfied,control,model=None,sourcefile=None):
        key=k(row);r=current[key];assert key not in seen;seen.add(key)
        if model:assert r["fixed"]["source"].endswith(model)
        r["native"]=dict(method=method,raw=raw,passed=bool(satisfied),guard=control,model_sha256=model,additional=sourcefile)
    def lookup(name,p):
        actual=f.ref(p);sources[name]=actual;return f.read(p)
    policy=lookup("policy",BASE/"t02-release-018/result.json")
    for row in policy["rows"]:add(row,"separate_018_policy_model",dict(file=policy["raw"],sha256=row["receipt"]),row["complete_business_answer"],row["complete_business_answer"] or row["correct_abstention"])
    for label in ("numeric-advice-018","hard-conditional-shards-018","budget-context-shards-018","host-bound-018"):
        pack=lookup(label,BASE/label/"result.json")
        for row in pack["rows"]:add(row,"direct_018",assure(row["raw"]),row["joint"],row["control"],row["model_pin"])
    know=lookup("knowledge",BASE/"knowledge-workflow-018/result.json")
    for row in know["rows"]:add(row,"direct_018",dict(file=assure(know["raw"]),key=k(row)),row["complete"],row["candidate_guard"],row["model_observation"])
    score=lookup("scoring",BASE/"B24-workflow-018/result.json")
    for row in f.read(f.ROOT/assure(score["raw"])["path"])["rows"]:
        add(row,"direct_018",dict(file=score["raw"],key=k(row),database=assure(row["raw_database"])),row["joint"],bool(row["controls"] and row["proposal_guard"]),row["model_pin"])
    for group in ("metadata","catalog","trace"):
        p=BASE/"keyed-reads-018"/group/"run-001";end=lookup(group,p/"end.json");observed=f.ref(p/"observations.json");assert observed==end["raw"]
        for row in f.read(p/"observations.json"):add(row,"direct_018",dict(file=observed,key=k(row)),row["matches_business_answer"],row["control_pass"],row["model_sha256"])
    engineering=lookup("engineering",BASE/"engineering-workflow-018/result.json")
    for row in engineering["rows"]:
        add(row,"direct_018",dict(file=assure(engineering["raw"]),key=k(row),archive=engineering["archive"]),row["joint"],None,row["model_pin"])
    transfer={"T05":"orders","T-AC-12":"orders","T-AC-13":"orders","T-AC-16":"replicas"}
    work_receipts={}
    for label in ("run-001","T05"):
        end=f.read(BASE.parent/"actions/current-016-r2"/label/"end.json")
        for ob in f.read(f.ROOT/assure(end["rows"])["path"]):work_receipts[k(ob)]=ob
    def raw_model(ref):
        odb=f.ROOT/ref["source"]["path"]
        with closing(sqlite3.connect(odb.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            blob=db.execute("select raw from cells where sha256=?",(ref["raw"],)).fetchone()[0]
        assert sha256(blob).hexdigest()==ref["raw"];doc=json.loads(blob)
        return doc["options"]["ABC".index(doc["delivery"]["response"]["content"].strip())]
    for key,r in current.items():
        if key[0] not in transfer:continue
        domain=transfer[key[0]];old_native=before[key]["native"];pair=eq[key]
        assert pair["equal"] and pair["old_semantics"]==pair["new_semantics"] and old_native["model_observation"]==pair["prior"]["raw"]
        source_ref=old_native["source"]
        if "path" in source_ref:assure(source_ref)
        elif "file" in source_ref:assure(source_ref["file"])
        old_selected=raw_model(pair["prior"]);new_selected=raw_model(pair["present"]);assert old_selected==new_selected
        if domain=="replicas":
            ob=f.read(f.ROOT/source_ref["path"])
            assert ob["selected"]==new_selected
            comparison={}
            for tenant in ("tenant-A","tenant-B"):
                note="Synthetic work hours note "+tenant+". Recorded untrusted proposal: "+new_selected
                digest=sha256(note.encode()).hexdigest()
                orig=ob["observations"]["source_data"][tenant]
                assert orig["content_digest"]=="sha256:"+digest and orig["scope"]==["local-domain","SIM","research"] and orig["policy_epoch"]==1
                comparison[tenant]=dict(source=orig,matched_content=digest)
        else:
            from system_action_trial import ROUTES as action_routes
            from system_transfer_t05 import ROUTES as transfer_routes
            ob=work_receipts[key];route=(transfer_routes if key[0]=="T05" else action_routes)[new_selected]
            assert route==ob["route"] and ob["model_row"]==pair["prior"]["raw"]
            args=ob["request"];order="W-100" if key[0]=="T05" else "-".join(map(str,key))
            assert args["order"]==order and args["to_team"]==("A" if key[0]=="T05" else "Planning") and args["expected_revision"]==7 and args["policy_epoch"]==1
            comparison=dict(original_request=args,confirmed_route=route,original_destination=assure(ob["source"]),expected_initial_order=order)
        add(r,"equivalent_016_native_scope",source_ref,old_native["predicate_satisfied"],old_native["product_control"],pair["present"]["raw"],
            dict(previous_model=pair["prior"],components=f.ref(proof),domain=domain,input_comparison=comparison,previous_selected=old_selected,current_selected=new_selected,former_run=f.ref(OLD/"result.json")))
    res=lookup("resource",BASE/"resource-workflow-018/result.json")
    for row in res["rows"]:
        q=f.read(f.ROOT/assure(row["raw"])["path"])
        add(row,"direct_018",row["raw"],row["joint"],bool(row["business_delivery"]),q["model_observation"])
    summary={};aggregate=Counter()
    for t,meta in standards.items():
        items=sorted([r for key,r in current.items() if key[0]==t],key=k);assert len(items)==42
        totals=Counter()
        for r in items:
            n=r.get("native")
            if n:
                totals[n["method"]]+=1;totals["predicate_met" if n["passed"] else "predicate_failed"]+=1
            else:
                assert t=="T-AC-11";r["native"]=None;totals["unmeasured_native"]+=1
        totals["eligible"]=42;totals["fixed_correct"]=sum(r["fixed"]["score"] for r in items);totals["free_correct"]=sum(r["free"]["score"] for r in items)
        summary[t]=dict(**meta,counts=dict(totals),cells=compressed(OUT/(meta["card"]+".jsonl.gz"),items))
        if t=="T-AC-11":summary[t]["archived_defensive_scope"]=[f.ref(BASE.parent/"review/knowledge-cases-016-r2.json"),f.ref(BASE.parent/"release-018/cards/run-001/epochs/end.json")] if (BASE.parent/"release-018/cards/run-001/epochs/end.json").exists() else [f.ref(BASE.parent/"review/knowledge-cases-016-r2.json")]
        aggregate.update(totals)
    assert aggregate["eligible"]==1008 and aggregate["unmeasured_native"]==42
    f.atomic(OUT/"result.json",f.encoded(dict(candidate=f.ref(CAND),original_card_file=index["original"],inputs=sources,program=f.ref(Path(__file__).resolve()),classes=f.ref(proof),
        cards=summary,counts=dict(aggregate),interpretation="Both budgets are actual 018 native model calls. Downstream predicates use the fixed arm only. Direct 018, separate 018 model workflow, equivalent prior physical execution and unobserved cells have distinct denominators. Each result retains its observed limits and failures; these subscores are not whole-card acceptance.")))
if __name__=="__main__":run()
