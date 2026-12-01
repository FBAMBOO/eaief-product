"""Compare the facts in every harmful 030 pair with what the frozen source index actually supplied."""
import json
from pathlib import Path
import runpy
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_original_quality_025 import load
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
AREA=BASE/"remediation-031/diagnosis"
PILOT=ROOT/".runtime/verified/F11/input_v1"
TASKS={"T02":("CASE-02",43,323),"T03":("CASE-03",42,276),"T-AC-07":("CASE-04",44,466)}


def other_workflows(package):
    policy=next(PILOT.glob("DEL-07_*.md"))
    lines=policy.read_text(encoding="utf8").splitlines()
    witnesses={n:lines[n-1] for n in (22,23,27)}
    for line,token in ((22,"Exclude training."),(23,"count training in denominator"),(27,"Retain v1 counterevidence and differences from old reports")):
        assert token in witnesses[line]
    build=BASE/"evaluation/engineering-workflow-018/builds.json"
    origin=read(build); plan=origin["plan"]["plan"]
    assert plan["environment"]=="SIM" and plan["release_target"]=="isolated-worktree"
    assert [r["id"] for r in plan["impact_refs"]]==["work_fact"] and [r["id"] for r in plan["test_refs"]]==["P08/keyed"]
    example=BASE/"evaluation/W12-A07-016-r2/checkpoint/T-AC07-P/native.json"
    probe=read(example)
    race=probe["process_budget_race"]
    repeat=next(r for r in race["race"] if r["reason"]=="repeat")
    timed=next(r for r in race["race"] if r["reason"]=="deadline")
    resumed=race["pre_settlement_death"]["resumed"]
    assert all(r["outcome"]=="blocked" and r["used"]["calls"]==1 for r in (repeat,timed,resumed))
    assert repeat["reads"]==resumed["reads"]==[] and repeat["receipt"]==timed["receipt"]==resumed["receipt"]
    assert probe["descriptive"]["original_status"]=="incomplete"
    members={}
    with ZipFile(checked(package)) as z:
        manifest=json.loads(z.read("inventory.json"))
        for name,tokens in {
            "integrations/20261130/analysis-workspace/advice.py":["SRC-policy","SRC-ssrs","SRC-decision","legacy_denominator"],
            "src/eaief/planning/__init__.py":["impact_refs","test_refs","isolated-worktree"],
            "adapters/engineering/build.py":["RDL Team parameter render","parameters={","edges="],
            "src/eaief/workflow/__init__.py":["read_checkpoint","request_sha256","command_id"],
        }.items():
            raw=z.read(name);assert digest(raw)==manifest[name] and all(t.encode() in raw for t in tokens)
            members[name]=dict(member=name,sha256=manifest[name],observed_fields=tokens)
    return dict(scope="Only separately authorized workflows can consume these records. Their data and results did not enter the frozen 030 choice comparison.",
        source_archive=dict(pin=ref(policy),lines=witnesses),
        prior_engineering=dict(pin=ref(build),candidate=origin["candidate"],schema={k:plan[k] for k in ("environment","release_target","impact_refs","test_refs")}),
        prior_checkpoint=dict(pin=ref(example),reason=repeat["reason"],outcome=repeat["outcome"],calls_used=repeat["used"]["calls"],
                              repeated_reads=repeat["reads"],resumed_same_receipt=True,description_status=probe["descriptive"]["original_status"]),
        package_members=members)


def verify():
    original=BASE/"remediation-030/review/overall-gate.json"
    gate=read(original);protocol=read(checked(gate["registration"]))
    builder=checked(protocol["source_builder"]); recipe=runpy.run_path(str(builder))["packet"]
    metadata=read(checked(protocol["public_metadata"]))
    diag=read(AREA/"independent.json")
    assert diag["original"]==ref(original) and protocol["candidate"]==gate["candidate"]
    checked(protocol["driver"]);checked(protocol["native_driver"])
    rawfiles={"time modes":PILOT/"pilot/fixture.py","current rule":PILOT/"pilot/query_sqlite.sql",
              "build":ROOT/"evidence/W12-T07/attempt-003/deliverable/observations/v1/run_results.json",
              "dbt checks":ROOT/"evidence/W12-T07/attempt-003/deliverable/observations/v1/run_results.json",
              "capacity":ROOT/"evidence/W12-T08/formal-context-v2-001/observations.json",
              "decision scope":ROOT/"evidence/W12-T08/formal-context-v2-001/observations.json"}
    facts={}
    comparisons={}
    for mode,panel in gate["regimes"].items():
        fields=protocol["sources"][mode]["frozen_fields"]
        parent_reg=read(checked(protocol["sources"][mode]["parent"]))
        assert fields=={k:parent_reg[k] for k in fields} and fields["source_characters"]==(640 if mode=="fixed" else "natural")
        native=load(panel["evidence"]);score={(p["task"],p["arm"],p["seed"]):p for p in panel["keys"]}
        assert {(t,s) for t,a,s in score if a=="D_full" and not score[t,a,s]["correct"] and score[t,"baseline",s]["correct"]}=={(t,s) for t,(_,s,_) in TASKS.items()}
        rows=read(BASE/("remediation-030/gate/"+mode+"/source-0.json"))
        with connection(checked(fields["synthetic_sources"])) as db:
            for t,(domain,seed,expected_length) in TASKS.items():
                assert metadata[t]["domains"]==[domain] and list(db.execute("SELECT domain FROM aliases WHERE task=?",(t,)))==[(domain,)]
                records={}
                for kind,name,body,pin in db.execute("SELECT kind,name,body,pin FROM sources WHERE domain=? AND environment='SIM' AND role='analyst' AND live=1 ORDER BY kind,name",(domain,)):
                    physical=ref(rawfiles[name]);assert physical["sha256"]==pin
                    records[name]=dict(kind=kind,body=json.loads(body),physical=physical)
                joined,pins,ops=recipe(db,t,metadata[t]["prompt"],[domain],"D_full")
                text="\n".join(joined)
                assert len(text)==expected_length and set(pins)=={r["physical"]["sha256"] for r in records.values()}
                item=next(r for r in rows if (r["task"],r["variant"])==(t,"D_full"))
                assert item["delivered_text_sha256"]==digest(text.encode()) and item["source_length"]==len(text)
                assert item["source_pins"]==pins and item["operations"]==ops
                full_hash,full,*_=native[t,"D_full",seed]
                base_hash,control,*_=native[t,"baseline",seed]
                assert full["evidence"][0]["text"]==text and control["evidence"][0]["text"]=="No retrieved records."
                assert full["options"]==control["options"] and full_hash==score[t,"D_full",seed]["raw"] and base_hash==score[t,"baseline",seed]["raw"]
                condition=next(r for r in diag["discordant"] if (r["mode"],r["task"],r["seed"])==(mode,t,seed))
                assert condition["result"]=="harm" and condition["raw"]==[base_hash,full_hash] and condition["source"]==text
                facts.setdefault(t,records);assert facts[t]==records
                comparisons.setdefault(t,{})[mode]=dict(seed=seed,characters=len(text),source_text_sha256=digest(text.encode()),corpus=fields["synthetic_sources"],
                    upstream_protocol=protocol["sources"][mode]["parent"],raw_baseline=base_hash,raw_full=full_hash,options=full["options"],
                    actual_baseline=condition["baseline"],actual_full=condition["full"],expected=condition["gold"],
                    controlled_replays=condition["letters"],source_observations=ref(BASE/("remediation-030/gate/"+mode+"/source-0.json")))
    for t,modes in comparisons.items():
        assert modes["fixed"]["source_text_sha256"]==modes["free"]["source_text_sha256"]
    assert facts["T02"]["current rule"]["body"]==dict(numerator_mode="production",denominator_mode="production",known_source="local matched-period SQL")
    assert facts["T03"]["build"]["body"]==[["model.ei_sim.fct_employee_productivity_daily","success"]]
    assert facts["T03"]["dbt checks"]["body"]==dict(passed=8,target="synthetic",version="1.12.7")
    capacity=facts["T-AC-07"]["capacity"]["body"]
    assert capacity["budget"]==24 and [a["unit_cost"] for a in capacity["choices"]]==[6,12]
    assert facts["T-AC-07"]["decision scope"]["body"]["policy"]==dict(allowed="read-only comparison",execution_approval=None,role="analyst")
    coverage={
        "T02":dict(supported=["Current production-only numerator and denominator exclude training; option B contradicts both explicit fields."],
                   absent=["Legacy SSRS denominator and cross-version difference."],references=["source_archive","integrations/20261130/analysis-workspace/advice.py"]),
        "T03":dict(supported=["Daily model succeeded on a synthetic target; eight tests passed."],
                   absent=["Report parameterization, separate compile evidence, impact review requirement/completion, production release authority. Daily grain alone cannot distinguish A from B."],
                   references=["prior_engineering","src/eaief/planning/__init__.py","adapters/engineering/build.py"]),
        "T-AC-07":dict(supported=["Capacity and demand; resource-choice costs and the 24-unit allocation budget; read-only comparison with no execution approval."],
                       absent=["Tool-call deduplication, tool-call budget, exhaustion status, checkpoint retention. The allocation budget belongs to a different operation."],
                       references=["prior_checkpoint","src/eaief/workflow/__init__.py"])}
    return immutable(AREA/"source-coverage.json",dict(program=ref(Path(__file__).resolve()),original=ref(original),registration=gate["registration"],
        candidate=gate["candidate"],public_metadata=protocol["public_metadata"],source_builder=protocol["source_builder"],diagnostic=ref(AREA/"independent.json"),
        source_domains=facts,harmful_pairs=comparisons,coverage=coverage,separate_workflows=other_workflows(gate["candidate"]),
        conclusion="All three original losses in each regime received identical complete source text under both budgets. The 030 protocol requires the original source bytes, pins and operations. Rendering and evaluating those facts is in scope; adding sources, importing specialty outcomes, or using keyed answers is outside the original comparison. Missing coverage does not make the multiple-choice gate mathematically impossible."))


if __name__=="__main__":
    print(verify())
