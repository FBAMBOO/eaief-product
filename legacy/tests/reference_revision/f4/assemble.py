"""Build a one-row-per-key F4 evidence index; readbacks, arms, controls and human scores remain distinct."""
from collections import Counter,defaultdict
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile
from matrix import ROOT,OUT,ARCHIVE,INPUTS,spec,now,write
from observe import src,digest,load

def run():
    old=ARCHIVE/"combined-final"; historical=load(old/"manifest.json")
    assert digest(old/"cells.jsonl.gz")==historical["rows_sha256"]
    with gzip.open(old/"cells.jsonl.gz","rt",encoding="utf8") as stream:
        rows={(d["task"],d["variant"],d["seed"]):d for d in map(json.loads,stream)}
    assert set(rows)=={(t,v,s) for t in spec["task_ids"] for v in spec["variants"] for s in spec["seeds"]}
    design=load(OUT/"trial-design.json");locked={(q["task"],q["arm"],q["seed"]):q for q in design["keys"]}
    missing={k for k,v in rows.items() if not v["business"]}
    assert set(locked)==missing and len(missing)==672
    controls={}
    for p in sorted((OUT/"runs").rglob("*.zip")):
        with ZipFile(p) as z:
            receipt=json.loads(z.read("receipt.json"))
            assert receipt["status"]=="passed" and z.testzip() is None and all(sha256(z.read(n)).hexdigest()==v for n,v in receipt["raw"].items())
            for task,count in receipt["checks"].items():
                k=(task,receipt["arm"],receipt["seed"])
                assert k in locked and k not in controls
                controls[k]=dict(run=src(p),checks=count,group=p.parent.name)
    assert set(controls)==missing
    rerun={}
    analysis=OUT/"revised-analysis-matrix"
    assert digest(analysis/"bindings.sqlite")==load(analysis/"manifest.json")["database"]
    with closing(sqlite3.connect((analysis/"bindings.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        for t,v,s,payload,authority in conn.execute("SELECT task,variant,seed,cli_stdout,authority FROM bindings"):
            rerun[t,v,s]=dict(source=src(analysis/"manifest.json"),database="bindings.sqlite",payload_sha256=sha256(payload).hexdigest(),
                              authority_sha256=sha256(authority).hexdigest(),kind="fresh actual business CLI")
    for name in ("revised-report-matrix","revised-advice-matrix-003"):
        path=OUT/name/"manifest.json";m=load(path)
        assert m["cell_count"]==42
        for j,item in enumerate(m["rows"]):
            k=item["task"],item["variant"],item["seed"]
            assert k not in rerun
            rerun[k]=dict(source=src(path),index=j,kind="fresh native workbook render" if item["task"]=="T03" else "fresh candidate U05 comparison and source reread")
    assert len(rerun)==252
    outrows=[];shards=[]
    for task in spec["task_ids"]:
        sub=[]
        for arm in spec["variants"]:
            for seed in spec["seeds"]:
                k=task,arm,seed
                v=rows[k];new=controls.get(k);reg=locked.get(k)
                result=dict(task=task,variant=arm,seed=seed,original_advisory_responses=v["drafts"],archived_business=v["business"],
                     repeated_archived_acceptance_readback=v["traces"],registered_advisory_arm=reg,added_native_control=new,
                     candidate_business_rerun=rerun.get(k),business_gold_score=None,full_end_to_end_verdict=None)
                sub.append(result)
        outrows.extend(sub)
        shards.append(dict(node=f"W12-B{len(shards)+1:02}",task=task,keys=len(sub),historical_business=sum(bool(r["archived_business"]) for r in sub),
                           added_native_controls=sum(r["added_native_control"] is not None for r in sub),current_rerun=sum(r["candidate_business_rerun"] is not None for r in sub),
                           state="MEASURED_DISCLOSED_KEYS_FORMAL_GRADING_OPEN"))
    dest=OUT/"registered-keys.jsonl.gz"
    with dest.open("xb") as f,gzip.GzipFile(fileobj=f,mode="wb",mtime=0) as z:
        for row in outrows:z.write((json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n").encode())
    history=load(OUT/"historical-observations.json")
    ref=ROOT/"evidence/reference-revision/20261130"
    ledger=load(ARCHIVE/"ledger.json")
    sysrows=[]
    for case in history["system_cases"]:
        name=case["id"]; n=name[4:6]
        if n=="10":action="PASS_NAMED_REFERENCE_ENGINEERING";reference=src(OUT/"ac10-reassessment.json")
        elif name=="T-AC09-P":action="NAMED_REFERENCE_GOLD_CORROBORATED";reference=src(OUT/"generic-engineering-003/two-watermarks.json")
        elif case["qualified_specialist_record_needed"]:action="PARTIAL_INDEPENDENT_QUALIFIED_RECORD_NEEDED";reference=None
        else:action="REUSED_SCOPED_EXECUTION_PENDING_CASE_DISPOSITION";reference=None
        sysrows.append(dict(node="SYS-"+name,case=name,ac=case["ac"],action=action,assertions=case["assertions"],supplement=reference,
                            unique_sources=len(case["sources"]),original_evidence=case["sources"]))
    acs=[dict(node=f"W12-A{i:02}",cases=[r["node"] for r in sysrows if r["ac"]==f"AC-{i:02}"],
              new_technical_disposition="PASS_NAMED_REFERENCE_ENGINEERING" if i==10 else None) for i in range(1,19)]
    cards={r["card"]:r for r in ledger["cards"]}
    for finding in history["finding_rows"]:
        card=cards[finding["node"]]
        finding["system_dependencies"]=[k for k in card["project_deps"] if k.startswith("SYS-")]
        finding["specialist_boundary"]=[r["node"] for r in sysrows if r["node"] in finding["system_dependencies"] and r["action"].startswith("PARTIAL")]
        finding["review_required"]="Exact registered finding corrections and all linked observed cases; independent code/architecture and negative-control review at P0." if finding["severity"]=="P0" else "Issue-level coverage of every specified correction and linked system case."
        finding["technical_disposition"]="SCOPED_IMPLEMENTATION_EVIDENCE"
        if finding["id"] in ("FND-21","FND-22"):
            finding["additional"]=[src(OUT/"registered-keys.jsonl.gz"),src(OUT/"budget-regimes/summary.json"),src(OUT/"draft-gate-001/readback.json")]
    qual=load(OUT/"budget-regimes/summary.json");g=load(OUT/"draft-gate-001/readback.json")
    assert qual["metrics"]["free"]["cells"]==qual["metrics"]["fixed"]["cells"]==1008 and [g["blocked"],g["ready"]]==[144,144]
    subjects={f"reference-{i}":src(ref/f"reference-product-{i:03}"/"EAIEF-REF.zip") for i in range(1,5)}
    write(OUT/"f4-readback.json",dict(observed_at=now(),node="W12-T11",state="PARTIAL_NO_FORMAL_F4",latest_candidate=subjects["reference-4"],
          manifest=src(dest),public_keys=1008,prior_native_business_keys=336,new_native_control_keys=672,new_native_control_runs=336,
          native_assertions=sum(controls[k]["checks"] for k in controls),new_native_runs_scope="Distinct key-level regression controls; each control is bound to historical actual advisory intervention but runs independently of the draft.",
          end_to_end_keys_with_formal_business_score=0,registered_shards=shards,subjects=subjects,prior_candidate=src(ARCHIVE/"product-candidate/EAIEF-SIM.zip"),
          candidate_deltas=[src(ref/f"reference-product-{i:03}"/"build.json") for i in range(1,5)],
          remediated_impacts=dict(analysis_keys=168,report_render_keys=42,workbench_decision_keys=42,current_report=src(OUT/"generic-engineering-003/receipts.json"),
              current_source_readback=src(OUT/"generic-engineering-003/two-watermarks.json"),
              affected_cases=["CASE-01","CASE-02","CASE-03","CASE-04","T-AC01-P/N/R","T-AC09-P/N/R","T-AC10-P/N/R"],
              historical_shards_unaffected=["T05: native WorkOrders unchanged","T06: knowledge storage unchanged"],
              deterministic_runners="Source, catalog, gates, knowledge, claim, score and handoff modules are unchanged across the product archives. The actions group reexecutes signed compiled reporting SQL and the unchanged WorkOrders path. New engineering builds, workbench and calendar CLI were tested separately on 004."),
          systems=sysrows,acceptance_nodes=acs,scenes=history["scenes"],findings=history["finding_rows"],quality_metrics=history["measures"],
          actual_quality_evidence=dict(bootstrap_and_holm=src(OUT/"latency-comparisons.json"),budget_profiles=src(OUT/"budget-regimes/summary.json"),
              raw_model_errors_per_protocol=72,blocked_at_authoritative_gate_per_protocol=72,control_result=src(OUT/"draft-gate-001/readback.json"),
              independently_reviewed_controls=[src(ref/f"f4-controls-independent-{i:03}"/"review.json") for i in (1,2)],
              pilot=src(ref/"pilot-independent-review-003/review.json"),reference_reporting=src(ref/"report-lifecycle-independent-002/review.json"),
              receiver_restart=src(ref/"subscription-crash-independent-001/review.json")),
          open_conditions=[
            dict(nodes=["W12-H01","W12-T04","W12-T11","W12-F21","W12-F22"],reason="Independent blinded business raters with evidence/role identifiers, disagreement resolution, preregistered Q06 business loss, noninferiority bounds and approved resource budget. Historical 24-task public regression, native user-visible controls and labelled arithmetic subproblems cannot supply these records."),
            dict(nodes=["SYS-T-AC02-N","SYS-T-AC11-P","SYS-T-AC11-N"],reason="Independent qualified evaluation evidence addressing the frozen original specialist security requirements on the declared object. Legitimate ordinary policy/withdrawal controls have been measured; no applicable complete independent original specialist report was submitted."),
            dict(nodes=["W12-T11","F4"],reason="Remaining per-case, CAP, finding, service-class and gate approvals in the live DAG. The business and security acceptance denominators cannot be made whole by counting component assertions."),
            dict(nodes=["F5"],reason="Separately commissioned specific site, target credentials, data/operations delegations, deployment/rollback window and site release decision.")]))

if __name__=="__main__":run()
