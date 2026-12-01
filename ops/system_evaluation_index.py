"""Publish the measured evaluation scopes and automatically observed UTC windows."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import ref, encoded, atomic
OUT=ROOT/"evidence/system-revision/005/evaluation"


def read(path):
    return json.loads(path.read_bytes())


def matrix(root):
    result=read(root/"result.json");protocol=read(root/"protocol.json")
    times=[];keys=set();stats=Counter()
    for r in result["rows"]:
        path=ROOT/r["path"];assert ref(path)==r
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task,arm,seed,start,end,raw in db.execute("select task,variant,seed,started,finished,raw from cells"):
                assert (task,arm,seed) not in keys and protocol["registered_at"]<=start<=end
                keys.add((task,arm,seed));times.extend((start,end))
                record=json.loads(raw);out=record["delivery"]
                stats["available_source_characters"]+=record["source_length"]
                if record["source_length"]:
                    stats["visible_source_bytes"]+=sum(len(d["text"].encode("utf8")) for d in record["evidence"])
                if out:
                    stats["receipts"]+=1
                    stats["input_tokens"]+=out["input_tokens"]
                    stats["output_tokens"]+=out["response"]["tokens_predicted"]
                else:
                    stats["budget_rejections"]+=1
    assert len(keys)==1008
    return dict(start=min(times),finish=max(times),unique_keys=len(keys),usage=dict(stats),
                result=ref(root/"result.json"),preregistration=ref(root/"protocol.json"),candidate=protocol["candidate"])


def run():
    rows={}
    for version in ("q06","q06-confirmation"):
        folder=OUT/version;snap=read(folder/"committed-output.json");r=read(folder/"result.json");p=read(folder/"protocol.json")
        rows[version]=dict(candidate_sha256=p["candidate"] if isinstance(p["candidate"],str) else p["candidate"]["sha256"],
            started=read(folder/snap["attempt"]/"start.json")["at"],finished=r["finished"],preregistration=ref(folder/"protocol.json"),
            runtime=ref(folder/"runtime.json"),raw=ref(folder/"committed-output.json"),result=ref(folder/"result.json"),outcome=r["outcome"])
    regimes=("decision-matrix","decision-matrix-free","decision-matrix-fixed-016-r2","decision-matrix-free-016-r2")
    for version in regimes:
        if (OUT/version/"result.json").is_file():rows[version]=matrix(OUT/version)
    period=read(OUT/"matrix/execution.json")
    rows["business-query-013"]={**period,"effect":"Scoped actual query and native raw source proof. 126 actual queries. Retained drafts were not consumed by this command."}
    for name,subject in (("t02","013"),("t02-release-016-r2","016-r2")):
        result=OUT/name/"result.json";policy=read(result)
        rows["business-policy-"+subject]=dict(start=min(v["started"] for v in policy["rows"]),finish=max(v["finished"] for v in policy["rows"]),
            result=ref(result),raw=policy["raw"],protocol=policy["protocol"],concrete_correct=policy["complete_answers"],
            correct_abstentions=policy["correct_abstentions"],measurements=len(policy["rows"]))
    for card in ("W12-T06","W12-A07"):
        folder=OUT/(card+"-016-r2");result=read(folder/"result.json")
        rows[card+"-016-r2"]=dict(start=min(v["started"] for v in result["entries"]),finish=max(v["finished"] for v in result["entries"]),
            protocol=result["protocol"],result=ref(folder/"result.json"),quantities={v["target"]:v["measurements"] for v in result["entries"]})
    register=OUT/"register-quantity";r=read(register/"result.json")
    rows["cited-quantity-candidate"]={**r,"start":read(register/"start.json")["at"],"end":r["finished"]}
    k=OUT/"knowledge-workflow";source=read(k/"raw.json")["rows"];kr=read(k/"result.json")
    rows["knowledge-workflow-013"]=dict(start=min(x["started"] for x in source),end=max(x["finished"] for x in source),
        protocol=ref(k/"protocol.json"),runtime=ref(k/"runtime.json"),raw=ref(k/"raw.json"),result=ref(k/"result.json"),
        reached=kr["correct"],guarded=kr["guarded"],measured=kr["measurements"])
    for name in ("resource-workflow","resource-workflow-bound"):
        res=OUT/name
        if not (res/"result.json").exists():continue
        result=read(res/"result.json")
        local=[read(ROOT/v["raw"]["path"]) for v in result["rows"]]
        rows[name+"-013"]=dict(start=min(x["started"] for x in local),finish=max(x["finished"] for x in local),
            result=ref(res/"result.json"),protocol=ref(res/"protocol.json"),product_correct=result["product_correct"],model_correct=result["model_correct"])
    recent=OUT/"q06-release-016-r2";r=read(recent/"result.json")
    rows["q06-016-r2"]=dict(start=read(recent/"start.json")["at"],end=r["finished"],candidate=read(recent/"protocol.json")["candidate"],
        result=ref(recent/"result.json"),protocol=ref(recent/"protocol.json"),observations=r["outputs"],
        model_joint=r["model_outcome"],deterministic=r["deterministic_outcome"],model_arm_results=r["by_arm"])
    report=dict(revision="CR-F2-005",data_origin="SYNTHETIC",runs=rows,workflow_inventory_at_initial_cut=ref(OUT/"workflow-coverage.json"),
        historical_resource_budgets=ref(OUT/"budget-readback.json"),
        node_material={"W06-T03":["q06","q06-confirmation","q06-016-r2"],"W12-H01":["q06-016-r2"],
           "TRIAL-I-EVALUATION":["q06-016-r2","cited-quantity-candidate"],"QUAL-I-EVALUATION":["q06-016-r2"],
           "W12-T04":["decision-matrix","decision-matrix-free","knowledge-workflow-013","business-query-013","business-policy-013"],
           "W12-F21":["decision-matrix","knowledge-workflow-013"],"W12-F22":["decision-matrix","decision-matrix-free","q06-016-r2"],
           "CHECK-P12":["decision-matrix","decision-matrix-free","q06-016-r2"]},
        scope="The two budget groups are each 1008 distinct task/arm/seed judgements. The 48-case holdouts have their own denominators. "
              "A decision answer or scoped component does not certify an entire business workflow; consult current independent and per-task receipts. "
              "Release 013 and 016-r2 are distinct candidate subjects.")
    for card in ("W12-T06","W12-A07"):
        report["node_material"][card]=[card+"-016-r2"]
    report["node_material"]["W12-T06"].append("business-policy-016-r2")
    for component in ("resource-workflow-013","resource-workflow-bound-013"):
        if component in rows:report["node_material"]["W12-T04"].append(component)
    for name in ("decision-matrix-fixed-016-r2","decision-matrix-free-016-r2"):
        if name in rows:
            for node in ("W12-T04","W12-F21","W12-F22","CHECK-P12"):report["node_material"][node].append(name)
    for name in ("resource-workflow-016-r2","knowledge-workflow-016-r2"):
        out=OUT/name
        if not (out/"result.json").exists():continue
        r=read(out/"result.json")
        times=[read(p) for p in out.glob("batch-*.json")]
        rows[name]=dict(start=min(t["start"] for t in times),finish=max(t["end"] for t in times),protocol=r["protocol"],inputs=r["inputs"],
           result=ref(out/"result.json"),measurements=r["measurements"],scores={k:r[k] for k in ("correct","guarded","product_correct","model_correct","joint") if k in r})
        report["node_material"]["W12-T04"].append(name)
    if (OUT/"W12-A07-016-r2/checkpoint/result.json").is_file():
        rows["W12-A07-016-r2"]["physical_wallets_and_query_witnesses"]=ref(OUT/"W12-A07-016-r2/checkpoint/result.json")
    ac=OUT/"W12-A15-N-016-r2";decision=read(ac/"result.json");execution=read(ac/"execution.json")
    rows["W12-A15-N-016-r2"]=dict(start=execution["start"],end=execution["end"],protocol=decision["protocol"],
        raw=decision["raw"],result=ref(ac/"result.json"),checks=decision["checks"])
    report["node_material"]["W12-A15"]=["W12-A15-N-016-r2"]
    if "knowledge-workflow-016-r2" in rows:report["node_material"]["W12-A15"].append("knowledge-workflow-016-r2")
    costs=OUT/"decision-costs-016-r2"
    if (costs/"result.json").exists():
        rows["decision-costs-016-r2"]=dict(protocol=ref(costs/"protocol.json"),result=ref(costs/"result.json"))
        for node in ("W12-T04","W12-F21","W12-F22"):report["node_material"][node].append("decision-costs-016-r2")
    shards=OUT/"benchmark-shards-016-r2/result.json"
    if shards.is_file():
        rows["original-benchmark-shards-016-r2"]=dict(result=ref(shards),cards=len(read(shards)["cards"]),regimes=2,cells_per_shard=42)
        for sheet in read(shards)["cards"]:report["node_material"][sheet]=["original-benchmark-shards-016-r2"]
    for task in ("W12-A03","W12-A05"):
        old=OUT/(task+"-negative-016-r2")
        if task=="W12-A05":old=old/"windows-observer"
        area=OUT/(task+"-remediation-018")
        if not (area/"result.json").is_file():continue
        data=read(area/"result.json")
        rows[task+"-016-r2-negative"]=dict(protocol=ref(old/"protocol.json"),result=ref(old/"result.json"),all_passed=read(old/"result.json")["passed"])
        rows[task+"-018"]=dict(protocol=ref(area/"protocol.json"),result=ref(area/"result.json"),original=data["original_scopes"],
            regression=data["new_scopes"],legacy=data["legacy_count"],all_passed=data["passed"],candidate=read(area/"protocol.json")["candidate"])
        if (area/"original-cases/result.json").is_file():rows[task+"-018"]["whole_card_observations"]=ref(area/"original-cases/result.json")
        report["node_material"][task]=[task+"-016-r2-negative",task+"-018"]
    for release in ("016-r2","018"):
        bundle=OUT/("business-shards-"+release)/"result.json"
        if bundle.is_file():
            doc=read(bundle)
            label="per-key-business-"+release
            rows[label]=dict(result=ref(bundle),candidate=doc["candidate"],coverage=doc.get("totals",doc.get("counts")))
            for t,card in doc["cards"].items():
                node=card.get("node",card.get("card"))
                report["node_material"].setdefault(node,[]).append(label)
            for node in ("W12-T04","W12-F21","W12-F22","CHECK-P12"):report["node_material"][node].append(label)
        for cohort,tasks in (("hard-conditional-shards",("W12-B11","W12-B12")),("budget-context-shards",("W12-B13","W12-B14")),
                ("host-replica-shards",("W12-B20","W12-B22")),("B24-workflow",("W12-B24",))):
            area=OUT/(cohort+"-"+release);final=area/"result.json"
            if not final.is_file():continue
            data=read(final);entry=dict(protocol=ref(area/"protocol.json"),result=ref(final),candidate=read(area/"protocol.json")["candidate"])
            if (area/"execution.json").is_file():entry["window"]=ref(area/"execution.json")
            else:
                receipts=[read(ROOT/r["raw"]["path"]) for r in data["rows"]]
                entry.update(start=min(r["started"] for r in receipts),end=max(r.get("ended",r.get("finished")) for r in receipts))
            rows[area.name]=entry
            for node in tasks:report["node_material"].setdefault(node,[]).append(area.name)
    current_shards=OUT/"benchmark-shards-018/result.json"
    if current_shards.is_file():
        rows["original-benchmark-shards-018"]=dict(candidate=read(current_shards)["candidate"],result=ref(current_shards),regimes=2,cards=24,each=42)
        for n in read(current_shards)["cards"]:report["node_material"].setdefault(n,[]).append("original-benchmark-shards-018")
    for name in ("W12-F03","W12-F04","W12-F14"):
        finding=OUT.parent/"findings/gate-findings-018/run-001/end.json"
        if finding.exists():
            end=read(finding);fkey=name+"-018-finding";rows[fkey]=dict(result=ref(finding),start=end["started"],end=end["finished"],measured=end["counts"][name])
            if name=="W12-F14":rows[fkey]["roles"]=ref(finding.parent.parent/"roles-002/end.json")
            report["node_material"][name]=[fkey]
    current_controls={"decision-costs-018":("W12-F21","W12-F22","W12-T04"),"numeric-advice-018":("W12-B01","W12-B07","W12-B15"),
        "host-bound-018":("W12-B20",),"t02-release-018":("W12-B02","W12-T06"),"resource-workflow-018":("W12-B04",),
        "knowledge-workflow-018":("W12-B06","W12-B21"),"engineering-workflow-018":("W12-B03","W12-B16")}
    for label,nodes in current_controls.items():
        area=OUT/label;rr=area/"result.json"
        if not rr.is_file():continue
        rows[label]=dict(protocol=ref(area/"protocol.json"),result=ref(rr),candidate=read(area/"protocol.json")["candidate"])
        if (area/"execution.json").is_file():rows[label]["execution"]=ref(area/"execution.json")
        for n in nodes:report["node_material"].setdefault(n,[]).append(label)
    for name in ("policy-quality-020","policy-product-022","policy-resolution-023","policy-purpose-024"):
        area=OUT/name;answer=area/"result.json"
        if not answer.is_file():continue
        contract=read(area/"protocol.json")
        raw={"policy-quality-020":"run-001/sealed-predictions.json","policy-product-022":"run-001/end.json"}.get(name,"end.json")
        rows[name]=dict(protocol=ref(area/"protocol.json"),result=ref(answer),candidate=contract["candidate"],raw=ref(area/raw))
        audit=OUT.parent/("review/"+name+".json")
        if audit.exists():rows[name]["independent"]=ref(audit)
        for node in ("W06-T03","W12-T04","W12-H01","W12-F22"):report["node_material"].setdefault(node,[]).append(name)
    for name,node in (("policy-native-024","W12-B02"),("context-native-024","W12-B14"),("host-native-024","W12-B20")):
        area=OUT/name;end=area/"result.json"
        if end.is_file():
            data=read(end)
            rows[name]=dict(candidate=data["candidate"],result=ref(end),counts=data["counts"],window=data["window"],protocol=data["protocol"])
            report["node_material"].setdefault(node,[]).append(name)
    current=OUT/"benchmark-shards-024/measurements.json"
    if current.is_file():
        doc=read(current)
        rows["original-benchmark-shards-024"]=dict(candidate=doc["candidate"],result=ref(current),regimes=2,cards=24,each=42)
        cost=OUT/"decision-costs-024/result.json"
        if cost.is_file():
            rows["original-benchmark-shards-024"]["costs"]=ref(cost)
        for n in read(ROOT/doc["cross_version"]["path"])["cards"]:report["node_material"].setdefault(n,[]).append("original-benchmark-shards-024")
        for n in ("W12-T04","W12-F21","W12-F22","CHECK-P12"):report["node_material"].setdefault(n,[]).append("original-benchmark-shards-024")
    business=OUT/"business-shards-024/result.json"
    if business.is_file():
        resolved=read(business)
        rows["per-key-business-024"]=dict(candidate=resolved["candidate"],result=ref(business),sources=resolved["source_dictionary"],coverage=resolved["counts"])
        for desc in resolved["cards"].values():report["node_material"].setdefault(desc["card"],[]).append("per-key-business-024")
        for node in ("W12-T04","W12-F21","W12-F22","CHECK-P12"):report["node_material"].setdefault(node,[]).append("per-key-business-024")
    transition=OUT/"transition-018-020/transition.json"
    if transition.is_file():
        report["transition_018_to_020"]=ref(transition)
    atomic(OUT/"run-index.json",encoded(report))


if __name__=="__main__":
    run()
