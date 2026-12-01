"""Join fixed/free model decisions and native workflow observations on their original 1,008 keys."""
from collections import Counter
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic, content, decode, encoded, read, ref, require, sha256


def key(r):
    return r["task"],r["variant"],r["seed"]


def build():
    run = d.RUN
    ev = run/"evaluation"
    initial = ref(ev/"workflow-coverage.json")
    original = read(initial)
    records = {key(r):dict(task=r["task"],variant=r["variant"],seed=r["seed"],
                           criterion=r["criterion"],previous_workflow_score=r["business_score"],
                           directly_observed=r["kind"],observation=r["witness"],limits=r["known_gap"])
               for r in original["rows"]}
    require(len(records)==len(original["rows"])==1008, "Original benchmark population changed")
    answers = read(ref(ev/"decision-matrix/fixed-answers.json"))
    sources = {"prior_workflow":initial}
    model_candidate = read(ref(ev/"decision-matrix/protocol.json"))["candidate"]
    for field,study in (("fixed","decision-matrix"),("free","decision-matrix-free")):
        sources[field] = ref(ev/study/"result.json")
        summary = read(sources[field])
        for piece in summary["rows"]:
            content(piece)
            path = d.ROOT/piece["path"]
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,arm,seed,raw,pin in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells"):
                    row = records[task,arm,seed]
                    require(field not in row and sha256(raw).hexdigest()==pin,"Duplicate key or changed model record")
                    event = decode(raw)
                    response = (event.get("delivery") or {}).get("response") or {}
                    pick = response.get("content","").strip()
                    row[field] = dict(score=int(pick==answers[task][str(seed)] and not response.get("truncated",False)),
                                      observed=pick,expected=answers[task][str(seed)],source=piece,row_sha256=pin)
        require(all(field in r for r in records.values()),"Incomplete model regime")
        actual = Counter()
        for (_,arm,_),r in records.items():
            actual[arm] += r[field]["score"]
        expected = summary.get("correct") or {arm:stats["correct"] for arm,stats in summary["stats"].items()}
        require(dict(actual)==expected,"Model scores disagree with the original regime")
    sources["actions"] = ref(run/"actions/run-001/end.json")
    sources["T05"] = ref(run/"actions/T05/end.json")
    for kind in ("actions","T05"):
        for event in read(read(sources[kind])["rows"]):
            row = records[key(event)]
            require(event["model_row"]==row["fixed"]["row_sha256"],"Work order consumed another model response")
            reading = event["workflow_source_read"] if kind=="T05" else event["after"]
            row["workflow_trial"] = dict(kind="synthetic_work_order",route=event["route"],source=event["source"],
                                         readback=reading["state"] if reading else None,observation=sources[kind])
            if kind=="T05":
                row["workflow_trial"]["criterion_score"] = int(bool(reading) and reading["state"]=="verified"
                                           and reading["after_team"]=="A" and reading["after_revision"]==8)
    knowledge = ref(ev/"knowledge-workflow/result.json")
    sources["knowledge"] = knowledge
    for item in read(knowledge)["rows"]:
        row = records[key(item)]
        require("workflow_trial" not in row,"Overlapping native workflow adjudication")
        row["workflow_trial"] = dict(kind="synthetic_knowledge_lifecycle",criterion_score=item["complete"],
                                     candidate_guard=item["candidate_guard"],observation=knowledge)
    engineering = run/"engineering/run-002"
    if (run/"review/engineering-016-r2.json").is_file():
        sources["engineering"] = ref(run/"review/engineering-016-r2.json")
        review = read(sources["engineering"])
        protocol = read(review["registration"])
        require(protocol["model_candidate"]==model_candidate,"Engineering model subject changed")
        witness = ref(engineering/"cells.jsonl")
        require(witness in review["run_binding"]["raw"],"Engineering rows were not independently reviewed")
        for line in content(witness).splitlines():
            item = decode(line)
            row = records[key(item)]
            require(item["raw_sha256"]==row["fixed"]["row_sha256"] and "workflow_trial" not in row,"Wrong engineering model input")
            effects = [effect["request"]["verb"] for effect in item["effects"]]
            row["workflow_trial"] = dict(kind="engineering_release",execution_candidate=protocol["execution_candidate"],
                                         effects=effects,refusals=len(item["refusals"]),observation=witness,
                                         criterion_score=int(row["fixed"]["score"] and effects==["deploy","rollback"]))
    resource = ev/"resource-workflow-bound/result.json"
    if resource.is_file():
        sources["resource"] = ref(resource)
        assessment = read(sources["resource"])
        for item in assessment["rows"]:
            row = records[key(item)]
            raw = read(item["raw"])
            require(raw["model_observation"]==row["fixed"]["row_sha256"] and "workflow_trial" not in row,"Wrong resource model input")
            row["workflow_trial"] = dict(kind="resource_advice",observation=item["raw"],model_policy=item["model_policy"],
                                         criterion_score=item["business_delivery"])
    sources["period_queries"] = ref(ev/"matrix/execution.json")
    binding = read(sources["period_queries"])["bindings"]
    content(binding)
    with closing(sqlite3.connect((d.ROOT/binding["path"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        for task,arm,seed,pin,raw in db.execute("SELECT task,variant,seed,receipt,actual FROM bindings"):
            target = records[task,arm,seed]
            require(target["observation"]==pin,"Query source and retention key disagree")
            output = decode(raw.encode() if isinstance(raw,str) else raw)
            target["native_query_control"] = dict(analysis=output["analysis"],source=binding,receipt=pin)
    book = [records[k] for k in sorted(records)]
    raw = gzip.compress(b"".join(json.dumps(r,ensure_ascii=False,separators=(",",":")).encode()+b"\n" for r in book),mtime=0)
    index = d.frozen_file(run/"coverage"/("keys-"+sha256(raw).hexdigest()+".jsonl.gz"),raw)
    groups = {}
    for task in sorted({k[0] for k in records}):
        group = [r for r in book if r["task"]==task]
        measured = [r for r in group if r["previous_workflow_score"] is not None or "workflow_trial" in r]
        values = [r.get("workflow_trial",{}).get("criterion_score",r["previous_workflow_score"]) for r in measured]
        groups[task] = dict(keys=len(group),fixed_correct=sum(r["fixed"]["score"] for r in group),
                            free_correct=sum(r["free"]["score"] for r in group),native_response_linked=len(measured),
                            scored_workflow_predicate=sum(v is not None for v in values),predicate_satisfied=sum(v or 0 for v in values))
    total = {k:sum(g[k] for g in groups.values()) for k in next(iter(groups.values()))}
    result = dict(revision=d.REVISION,model_candidate=model_candidate,keys=index,sources=sources,tasks=groups,total=total,
                  interpretation="Select the theme to score with the actual workflow. The extra source release only counts in the measured business case; the complete system assertion and the current build-up are used to use a card-by-card ledger.")
    atomic(run/"coverage/current.json",encoded(result))
    return total


if __name__=="__main__":
    print(build())
