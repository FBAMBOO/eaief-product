"""Exercise frozen profile and deterministic rule engines separately from hidden business evaluation."""
import argparse
from collections import Counter,defaultdict
from copy import deepcopy
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

from obligations import discover_rounds,stage_gate

ROOT=Path(__file__).resolve().parents[2]
def sha(b):return hashlib.sha256(b).hexdigest()
def save(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding="utf8")


def verify(inputs,names):
    with (ROOT/"evidence/baselines/members.tsv").open(encoding="utf-8-sig") as f:
        expected={r["source"]:r["sha256"] for r in csv.DictReader(f,delimiter="\t")}
    pins={name:sha((inputs/name).read_bytes()) for name in names}
    if any(expected.get(n)!=v for n,v in pins.items()):raise ValueError("changed original input")
    return pins


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
    return module


def stage(inputs,out):
    directory=inputs/"F11/f1/p04"
    paths=["F11/f1/p04/"+n for n in ("gate.py","run.py","enrich.py","build_profiles.py","profile_pins.json","atoms.txt")]
    paths+=["F11/contracts/requirement_profiles.json","F11/contracts/eaief.v2.schema.json"]
    pins=verify(inputs,paths)
    sys.path.insert(0,str(directory))
    engine=load("gate",directory/"gate.py")
    fixture=load("eaief_f11_fixture",directory/"run.py")
    proof=ROOT/"evidence/X-SCOPE-W05-T02/independent-protocol/profiles.json"
    commitment=json.loads((proof.parent/"commitment.json").read_bytes())
    if sha(proof.read_bytes())!=commitment["expected_sha256"]:raise ValueError("independent oracle changed")
    rows=[];reports=[]
    def check(case,want,seen):rows.append(dict(case=case,expected=want,actual=seen,passed=want==seen))
    for ref in json.loads(proof.read_bytes()):
        cap=ref["capability"];phase=ref["stage"];name=ref["profile"]
        env=fixture.fixture([cap],phase,risk=dict.fromkeys(engine.DIMENSIONS,3))
        floor=engine.select(env["registry"],[cap],phase)
        clean=stage_gate(engine,env)
        check(name+"/minimum",ref["minimum_ids"],sorted(floor))
        check(name+"/positive","Ready",clean["decision"])
        reports.append(dict(profile=name,floor_ids=sorted(floor),report=clean))
        for key in ref["hard"]:
            removed=[v for k,v in floor.items() if k!=key]
            check(name+"/"+key+"/floor_omission","Blocked",stage_gate(engine,env,submitted_floor=removed)["decision"])
            stripped={k:v for k,v in env["evidence"].items() if k!=key}
            check(name+"/"+key+"/evidence_omission","Blocked",stage_gate(engine,env|{"evidence":stripped})["decision"])
        check(name+"/empty_floor","Blocked",stage_gate(engine,env,submitted_floor=[])["decision"])
        check(name+"/unverified_model", "Blocked",stage_gate(engine,env,model_ids=["proposed"])["decision"])
        rule=deepcopy(next(iter(floor.values())));rule.update(id="extra",origin="dynamic",dependencies=[],alternatives=[])
        rule["source_constraints"]["field"]="extra";rule["condition"]={"op":"const","value":True}
        att={"verified":True,"tenant":env["binding"].tenant,"epoch":env["binding"].epoch,"rule":rule}
        check(name+"/new_unsupported","Blocked",stage_gate(engine,env,["extra"],{"extra":att})["decision"])
        extra=dict(env["evidence"],extra=[fixture.proof(rule,env["binding"],i) for i in range(rule["evidence_rule"]["min_independent_roots"])])
        check(name+"/new_evidence_reopens","Ready",stage_gate(engine,env|{"evidence":extra},["extra"],{"extra":att})["decision"])
    fixture.dependency_and_truth();fixture.negative_paths();fixture.bounded_loop()
    for event in fixture.EVENTS:check("frozen/"+event["group"]+"/"+event["case"],event["expected"],event["actual"])
    with (out/"gates.jsonl").open("w",encoding="utf8") as f:
        for item in reports:f.write(json.dumps(item)+"\n")
    with (out/"checks.jsonl").open("w",encoding="utf8") as f:
        for item in rows:f.write(json.dumps(item)+"\n")
    save(out/"enrichment-traces.json",fixture.RAW)
    return dict(checks=len(rows),failures=[v["case"] for v in rows if not v["passed"]],templates=len(reports),
                frozen_files=pins,expected_sha256=sha(proof.read_bytes()),business_evaluation=None)


def discovery(inputs,out):
    paths=["E2/reasoning/candidate.py","E2/review/reasoning/inputs.json","E2/review/reasoning/gold.json",
           "E3/governance/G1/norms.json","E3/governance/G1/mixed.json","E3/governance/G1/G1-subject.json"]
    pins=verify(inputs,paths);engine=load("frozen_reasoning",inputs/paths[0])
    cases=json.loads((inputs/paths[1]).read_bytes());gold=json.loads((inputs/paths[2]).read_bytes())
    refs={x["key"]:x for x in gold};rows=[]
    families=defaultdict(Counter)
    for c in cases:
        key=c["key"];rules=c["rules"];ref=refs[key];expected=set(ref["required"])
        result=discover_rounds(engine.discover,c["action"],c["jurisdiction"],rules[:1],rules[1:],c["facts"],c["catalog"])
        first,final=result["first"],result["final"]
        gaps=sorted(expected-set(first["required"]))
        fail=any(final[k]!=ref[k] for k in ("required","disposition","supporting_fact_ids"))
        family=c["action"]+" / "+c["jurisdiction"]
        score=families[family];score["cases"]+=1;score["expected_atoms"]+=len(expected)
        score["first_found"]+=len(expected.intersection(first["required"]));score["final_found"]+=len(expected.intersection(final["required"]))
        score["false_release"]+=int(final["disposition"]=="established" and ref["disposition"]!="established")
        score["false_block"]+=int(final["disposition"]!="established" and ref["disposition"]=="established")
        rows.append(dict(key=key,family=family,first=first,final=final,expected=ref,first_gaps=gaps,
                         supplemental=result["supplemented"],retired=result["retired_after_specific_rule"],passed=not fail))
    mixed=json.loads((inputs/paths[4]).read_bytes())["cases"]
    for j,c in enumerate(mixed):
        # These signed negative fixtures use the same fixed action and jurisdiction.
        actual=engine.discover("issue","s",c["rules"],c["facts"],[])
        expected=c["expected"]
        rows.append(dict(key=f"mixed-{j}",final=actual,expected=expected,passed=all(actual[k]==v for k,v in expected.items())))
    with (out/"discovery.jsonl").open("w",encoding="utf8") as f:
        for x in rows:f.write(json.dumps(x)+"\n")
    return dict(checks=len(rows),failures=[x["key"] for x in rows if not x["passed"]],families=families,
                frozen_files=pins,observation="Previously exposed synthetic G1/E2 fixtures. No independent business expert input.",
                business_discovery_threshold=None,business_gold=None,formal_business_discovery="HOLD")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("kind",choices=["T02","T03"])
    for k in ("inputs","plan","out"):p.add_argument(k,type=Path)
    a=p.parse_args();node="X-SCOPE-W05-"+a.kind
    if sha(a.plan.read_bytes())!="2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0":raise ValueError("plan")
    with zipfile.ZipFile(a.plan) as z:
        card=next(c for c in json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"] if c["id"]==node)
    a.out.mkdir(parents=True,exist_ok=False);save(a.out/"criteria.json",card["detail"])
    save(a.out/"subject.json",dict(node=node,operation=card["detail"]["operation"],
        components={"experiments/W05/"+n:sha(Path(__file__).with_name(n).read_bytes()) for n in ["obligations.py","run.py"]},
        claim="F0 bounded deterministic adapter; original G1 grants retain their exact scope."))
    result=stage(a.inputs,a.out) if a.kind=="T02" else discovery(a.inputs,a.out)
    save(a.out/"manifest.json",dict(result,executor="Codex /root/baselines",formal_acceptance=False,
                                    artifacts={p.name:sha(p.read_bytes()) for p in a.out.iterdir()}))
    print(node,result["checks"],result["failures"][:8]);raise SystemExit(bool(result["failures"]))
