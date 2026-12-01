"""Publish the CR-F2-005 isolated reference queue and its content-addressed evidence."""
import argparse
from collections import Counter, deque
import csv
from contextlib import closing
from datetime import datetime, timezone
from graphlib import TopologicalSorter
from html import escape
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import quote
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference_dispatch as old
from reference_dispatch import atomic, content, decode, encoded, fingerprint, read, ref, require
from project_scope_registration import case_writer

ROOT = old.ROOT
REVISION = "CR-F2-005"
BASE = ROOT / "baseline-revisions" / REVISION
RUN = ROOT / "evidence/system-revision/005"
QUEUE = RUN / "dispatch"
PAGE = ROOT / "evidence/admission"
RESEARCH_CHECKERS = {
    "upstream_guardrails_042":"remediation-042/post-generation/upstream-guardrails/verify.py",
    "independent_delivery_042":"remediation-042/post-generation/independent-delivery-review/verify.py",
    "atomic_format_boundary_042":"remediation-042/format-boundary/verify.py",
    "score_format_boundary_042":"remediation-042/format-boundary/score.py",
    "sourcecheck_043":"remediation-043/claim-lifecycle/upstream/verify.py",
    "claim_lifecycle_043":"remediation-043/claim-lifecycle/independent/verify.py",
    "claim_identity_14b_043":"remediation-043/claim-lifecycle/identity-14b-replay/verify.py",
    "original_14b_041":"remediation-040/model-14b/evaluate_review.py",
    "effects_14b_041":"remediation-040/model-14b/paired_effects.py",
    "token_matrix_14b_041":"remediation-040/model-14b/verify_token_matrix.py",
    "projection_upstream_043":"remediation-043/retrieval-projection/upstream-langchain/check.py",
    "projection_preflight_043":"remediation-043/retrieval-projection/review.py",
    "projection_development_043":"remediation-043/retrieval-projection/review.py",
    "projection_strict_043":"remediation-043/retrieval-projection/verify_strict.py",
}
STATES = {"AUTO_ADMITTED":"Eligible for isolated execution","READY":"Executable","ACCEPTED":"Accepted for this revision",
          "ACCEPTED_PRIOR_SCOPE":"Accepted within the original test scope","WAIT_DEPENDENCIES":"Awaiting technical dependencies","PARTIAL_EVIDENCE":"Partial evidence available",
          "MEASURED_FAILURE":"Measured result below threshold","DEFERRED_SITE":"Handled separately for each site"}

# These local checkers reopen source records and refuse a conflicting saved assessment.
# Input files select evidence, never the command line or executable.
CHECKERS = {"verify_system_source":"verify","verify_system_evaluation":"verify","verify_system_q06_confirmation":"verify",
            "verify_system_operations":"verify","verify_system_platform":"verify","verify_system_business":"citation",
            "verify_system_actions":"verify","verify_system_quantity":"verify","verify_system_choices":"verify",
            "verify_system_action_controls":"verify","verify_system_knowledge":"verify","verify_system_free":"verify",
            "verify_system_installed":"quantity","verify_system_joint":"verify","verify_system_retests":"verify",
            "verify_system_advice_retest":"verify","verify_system_engineering":"verify","verify_system_cards":"verify",
            "verify_system_ac07":"verify","verify_system_inspector":"verify","verify_system_numeric":"verify",
            "verify_system_engineering_case":"verify","verify_system_order_cases":"verify","verify_system_host_sharing":"verify",
            "verify_system_gatecases":"verify","verify_system_f06":"verify","verify_system_catalog_cases":"verify",
            "verify_system_trace_failure":"verify","verify_system_knowledge_cases":"verify","verify_system_wave_time":"verify",
            "verify_system_gate_regression":"verify","verify_system_empty_observation":"verify","verify_system_source_cases":"verify",
            "verify_system_trace_governed":"verify","verify_system_finding_knowledge":"verify",
            "verify_system_corrections_018":"verify","verify_system_corrected_floor":"verify",
            "verify_system_corrected_cases":"verify","verify_system_platform_018":"verify","verify_system_orders_018":"verify",
            "verify_system_release_cases_018":"verify","verify_system_joint_018":"verify",
            "verify_system_matrix_pair_016":"verify","verify_system_temporal_cases":"verify",
            "verify_system_engineering_018":"verify","verify_system_inspector_018":"verify",
            "verify_system_time_018":"verify","verify_system_host_018":"verify","verify_system_f07_018":"verify",
            "verify_system_gates_018":"verify","verify_system_knowledge_018":"verify","verify_system_safety_counts":"verify",
            "verify_system_numeric_018":"verify","verify_system_actions_current":"verify","verify_system_native_controls":"verify",
            "verify_system_action_controls_current":"verify","verify_system_engineering_current":"verify","verify_system_keyed_reads":"verify",
            "verify_system_numeric_choices":"verify","verify_system_late_arrivals":"verify","verify_system_keyed_readback":"verify",
            "verify_system_evidence_lineage":"verify","verify_system_gate_findings":"verify",
            "verify_system_shard_completion":"verify","verify_system_lineage_020":"verify",
            "verify_system_remaining_findings":"verify","verify_system_f06_current":"verify",
            "verify_system_inspector_installed":"verify","verify_system_affected_relations":"verify",
            "verify_system_metadata_latency":"verify","verify_system_numeric_020":"verify",
            "verify_system_catalog_transition":"verify","verify_system_matrix_pair_018":"verify","verify_system_matrix_pair_024":"verify",
            "verify_system_audit_retention":"verify","verify_system_advice_018":"verify","verify_system_018_business":"verify",
            "verify_system_publication_audit_021":"verify","verify_system_inspector_021":"verify",
            "verify_system_policy_quality":"verify","verify_system_measured_shard_transition":"verify",
            "verify_system_scoped_successor":"verify","verify_system_latency_successor":"verify",
            "verify_system_safety_counts_021":"verify","verify_system_business_transition_021":"verify",
            "verify_system_policy_022":"verify","verify_system_workflow_impact":"verify","verify_system_policy_023":"verify",
            "verify_system_evaluation_workspace_021":"verify","verify_system_policy_024":"verify","verify_system_resource_retry_021":"verify",
            "verify_system_release_cases_024":"verify","verify_system_inspector_024":"verify","verify_system_publication_audit_024":"verify",
            "verify_system_context_gates_024":"verify","verify_system_audit_retention_024":"verify",
            "verify_system_lineage_024":"verify","verify_system_engineering_024":"verify",
            "verify_system_joint_024":"verify","verify_system_advice_024":"verify","verify_system_query_gate_024":"verify",
            "verify_system_orders_024":"verify","verify_system_engineering_action_cases_024":"verify",
            "verify_system_gate_findings_024":"verify","verify_system_numeric_024":"verify",
            "verify_system_impacted_benchmarks_024":"verify","verify_system_host_benchmark_024":"verify","verify_system_host_024":"verify",
            "verify_system_platform_024":"verify","verify_system_f06_024":"verify",
            "verify_system_knowledge_resource_024":"verify","verify_system_resource_case_024":"verify",
            "verify_system_business_cards_024":"verify",
            "verify_system_registry_scale_024":"verify","verify_system_workflow_recovery_024":"verify",
            "verify_system_defensive_scope_024":"verify",
            "verify_system_workflow_matrix_024":"verify","verify_system_checkpoint_matrix_024":"verify",
            "verify_system_position_quality":"verify","verify_system_weight_quality_024":"verify",
            "verify_system_scope_gates_024":"verify","verify_system_evaluation_workspace_024":"verify","verify_system_safety_counts_024":"verify",
            "verify_system_source_binding_025":"verify","verify_system_named_cli_025":"verify",
            "verify_system_platform_progress_025":"verify","verify_system_service_entry_027":"verify",
            "verify_system_service_entry_028":"verify","verify_system_native_operations_030":"verify",
            "verify_system_model_qualification_030":"verify","verify_system_retrieval_qualification":"verify",
            "verify_system_subscriber_boundary_031":"verify","verify_system_subscriber_policy_reports":"report",
            "verify_system_subscriber_cancellation_overlap":"verify","verify_system_subscriber_component_restart":"verify",
            "verify_retrieval_integration_033":"qualification","verify_retrieval_integration_034":"qualification","verify_system_subscriber_integration_033":"verify",
            "verify_system_subscriber_integrated_recovery_033":"verify","verify_legal_legacy_preview_034":"verify",
            "verify_reference_qualification_035_036":"verify","verify_context_withdrawal_036":"verify",
            "verify_report_delta_receiver_037":"verify","verify_keyed_withdrawal_037":"verify",
            "verify_mcp_interop_037":"verify","verify_legacy_recovery_037":"verify",
            "verify_prompt_fidelity_035_037":"verify","verify_buildbot_report_037":"verify",
            "verify_locator_qualification_037":"verify","verify_codex_mcp_039":"verify","verify_claude_mcp_039":"verify"}


def replay(link, report):
    verifier = report["recalculator"]
    path = ROOT/verifier["path"]
    require(path.stem in CHECKERS and path == ROOT/"ops"/(path.stem+".py"), "Unknown independent calculation")
    driver = ("import importlib,json,sys;from pathlib import Path;"
              "sys.path.insert(0,sys.argv[1]);fn=getattr(importlib.import_module(sys.argv[2]),sys.argv[3]);"
              "argtype=Path if sys.argv[2] in ('verify_system_operations','verify_system_platform','verify_system_retests') else str;"
              "print(json.dumps(fn(*map(argtype,sys.argv[4:]))))")
    args = [sys.executable,"-I","-B","-X","utf8","-c",driver,str(ROOT/"ops"),path.stem,CHECKERS[path.stem]]
    if path.stem in ("verify_system_operations","verify_system_platform","verify_system_retests","verify_system_platform_018","verify_system_platform_024"):
        args.append(str((ROOT/report["execution"]["path"]).parent))
    elif path.stem=="verify_system_retrieval_qualification":
        version = Path(report["run_binding"]["candidate"]["path"]).parent.parent.name.removeprefix("release-")
        require(version in ("031","032"),"Unknown retrieval qualification build")
        args.append(version)
    elif path.stem=="verify_reference_qualification_035_036":
        version = Path(report["run_binding"]["candidate"]["path"]).parent.parent.name.removeprefix("release-")
        require(version in ("035","036"),"Unknown reference qualification build")
        args.append(version)
    elif path.stem=="verify_system_subscriber_policy_reports":
        label=Path(report["registration"]["path"]).parent.parent.name
        require(label in ("subscription-policy","subscriber-audit-component"),"Unknown subscription policy run")
        args[-1]="component" if label=="subscriber-audit-component" else "parent_030"
    elif path.stem=="verify_system_subscriber_integration_033":
        require("subscriber/attempt-001" in report["registration"]["path"],"Incorrect 033 normal subscriber run")
        args.append("api")
    elif path.stem=="verify_system_platform_progress_025":
        args.append(next(iter(report["nodes"])))
    elif path.stem=="verify_system_cards":
        require(len(report["nodes"])==1,"Single task required for card replay")
        args.append(next(iter(report["nodes"])))
    elif path.stem in ("verify_system_numeric","verify_system_numeric_018","verify_system_numeric_020","verify_system_numeric_024"):
        sign, = [k for k in report["nodes"] if k in ("SIGN-AC01","SIGN-AC09")]
        args.append(sign.removeprefix("SIGN-"))
    elif path.stem in ("verify_system_order_cases","verify_system_orders_018"):
        args.append((ROOT/report["registration"]["path"]).parent.parent.name)
    elif path.stem=="verify_system_orders_024":
        args.append("orders" if "W12-A12" in report["nodes"] else "recovery")
    elif path.stem=="verify_system_engineering_action_cases_024":
        args.append("CASE-03" if "W12-T07" in report["nodes"] else "CASE-05")
    elif path.stem in ("verify_system_knowledge_resource_024","verify_system_resource_case_024"):
        args.append("CASE-06" if "W12-T10" in report["nodes"] else "CASE-04")
    elif path.stem in ("verify_system_impacted_benchmarks_024","verify_system_host_benchmark_024"):
        args.append("context" if "W12-B14" in report["nodes"] else "host")
    elif path.stem in ("verify_system_gate_regression","verify_system_empty_observation"):
        args.append("03" if path.stem=="verify_system_gate_regression" else "05")
    elif path.stem in ("verify_system_corrected_cases","verify_system_corrections_018"):
        args.append("03" if any("AC03" in k or k=="W12-A03" for k in report["nodes"]) else "05")
    elif path.stem=="verify_system_temporal_cases":
        args.append("018" if "/release-018/" in report["run_binding"]["candidate"]["path"] else "016")
    elif path.stem=="verify_system_safety_counts":
        args.append("019" if "/release-019/" in report["run_binding"]["candidate"]["path"] else "018")
    elif path.stem in ("verify_system_gate_findings","verify_system_gate_findings_024"):
        args.append("phase" if "W12-F14" in report["nodes"] else "gate")
    elif path.stem=="verify_system_remaining_findings":
        args.append("scope" if "W12-F13" in report["nodes"] else "state")
    elif path.stem=="verify_system_measured_shard_transition":
        args.append(next(iter(report["nodes"])))
    elif path.stem=="verify_system_latency_successor":
        args.append(Path(report["registration"]["path"]).parent.name)
    elif path.stem=="verify_system_business_transition_021":
        folder=Path(report["registration"]["path"]).parent.parent.name
        args.append(folder.removeprefix("business-").removesuffix("-018-inputs"))
    elif path.stem in ("verify_system_inspector_installed","verify_system_scoped_successor"):
        args.append(Path(report["run_binding"]["candidate"]["path"]).parent.parent.name.removeprefix("release-"))
    elif path.stem in ("verify_system_numeric_choices","verify_system_keyed_reads","verify_system_keyed_readback","verify_system_native_controls"):
        release="018" if "/release-018/" in report["run_binding"]["candidate"]["path"] else "016-r2"
        group=Path(report["registration"]["path"]).parent
        if path.stem in ("verify_system_keyed_reads","verify_system_keyed_readback"):
            args.extend((release,group.parent.name))
        elif path.stem=="verify_system_native_controls":
            args.extend((group.name.split("-shards-")[0],release))
        else:
            args.append(release)
    process = subprocess.run(args,cwd=ROOT,capture_output=True,text=True,encoding="utf8",timeout=300)
    require(process.returncode == 0 and process.stdout.strip(), "Independent replay failed: "+process.stderr[-1200:])
    output = json.loads(process.stdout.strip().splitlines()[-1])
    require(output == link,"Independent program produced a different assessment")
    return dict(assessment=link["sha256"],recalculator=verifier,replayed_at=stamp())


def stamp():
    return datetime.now(timezone.utc).isoformat()


def frozen_file(path, body):
    if not path.exists():
        atomic(path, body)
    require(path.read_bytes() == body, "Conflicting immutable artifact: " + str(path))
    return ref(path)


def activation_inputs():
    manifest = ref(BASE / "manifest.json")
    m = read(manifest)
    digest = fingerprint({k:m[k] for k in ("revision","previous","files")})
    require(m["revision"] == REVISION and m["candidate_sha256"] == digest, "Wrong baseline digest")
    for path, pin in m["files"].items():
        content({"path":path,"sha256":pin}, BASE)
    direction = ref(RUN/"governance/direction.json")
    decision = read(direction)
    require(content(decision["source"]).rstrip(b"\r\n") == (BASE/"owner-message.txt").read_bytes().rstrip(b"\r\n"),
            "Change direction mismatch")
    prior = read(decision["previous_activation"])
    history = read(decision["previous_ledger"])
    require(prior["revision"] == history["revision"] == m["previous"]["revision"] == "CR-F2-004" and
            prior["candidate_sha256"] == history["baseline"] == m["previous"]["candidate_sha256"], "Unbound predecessor")
    checked = ref(RUN/"review/baseline.json")
    review = read(checked)
    content(review["recalculator"])
    require(review["revision"] == REVISION and review["status"] == "PASS" and review["candidate_sha256"] == digest
            and review["manifest"] == manifest
            and review["owner_direction"] == direction and review["previous_ledger"] == decision["previous_ledger"]
            and review["reviewer"] != review["producer"] and review["checks"], "Independent change review mismatch")
    return dict(revision=REVISION,status="ACTIVE",candidate_sha256=digest,manifest=manifest,owner=direction,
                previous_activation=decision["previous_activation"],previous_ledger=decision["previous_ledger"],
                independent_review=checked)


def apply_review(link, activation, nodes):
    """Only consume the independently produced evaluation and the exact run artifacts it reopened."""
    report = read(link)
    require(report["revision"] == REVISION and report["candidate_sha256"] == activation["candidate_sha256"],
            "Evaluation reviewed under a different baseline")
    register = read(report["registration"])
    execution = read(report["execution"])
    content(report["recalculator"])
    binding = report["run_binding"]
    candidate = binding["candidate"]
    registered_candidate = register.get("execution_candidate",register.get("candidate"))
    require(registered_candidate in (candidate,candidate["sha256"]) and binding["runner"] != report["recalculator"]
            and binding["isolation"] and binding["raw"] and binding["window_sources"], "Unbound run or independent scorer")
    datasets = binding["dataset"] if isinstance(binding["dataset"],list) else [binding["dataset"]]
    require(datasets and all(isinstance(p,dict) and set(p)>={"path","sha256"} for p in datasets), "Missing dataset binding")
    for source in (candidate,*datasets,binding["runner"]):
        content(source)
    missing_times = {binding[k].encode() for k in ("registered_at","started_at","ended_at")}
    for source in [report["registration"],report["execution"],*binding["window_sources"],*binding["raw"]]:
        require(isinstance(source,dict) and set(source)>={"path","sha256"}, "Incomplete original evidence reference")
        body = content(source)
        if missing_times:
            missing_times = {t for t in missing_times if t not in body}
        if missing_times and report["recalculator"]["path"] in ("ops/verify_system_engineering.py","ops/verify_system_engineering_current.py") and source["path"].endswith("/native.zip"):
            with ZipFile(io.BytesIO(body)) as archive:
                for version in ("v1","v2"):
                    invocation = decode(archive.read(f"verified/observations/{version}/run_results.json"))["metadata"]["invocation_started_at"]
                    missing_times.discard(datetime.fromisoformat(invocation).isoformat().encode())
    linked = report["registration"]["sha256"].encode() in encoded(execution)
    composite_runs={"ops/verify_system_lineage_020.py":2,"ops/verify_system_publication_audit_021.py":3,
                    "ops/verify_system_release_cases_024.py":2,"ops/verify_system_publication_audit_024.py":2,
                    "ops/verify_system_evaluation_workspace_021.py":2,"ops/verify_system_evaluation_workspace_024.py":2,
                    "ops/verify_system_query_gate_024.py":2}
    count=composite_runs.get(report["recalculator"]["path"])
    if report["recalculator"]["path"]=="ops/verify_system_defensive_scope_024.py":
        inspector=RUN/"release-024/inspector/run-001"
        source=ROOT/report["execution"]["path"]
        ordinary=ref(source.with_name("registration.json"))
        ui=ref(inspector/"U04/end.json")
        linked=(binding["window_sources"]==[report["registration"],ui,ordinary,report["execution"]]
                and report["registration"]==ref(inspector/"protocol.json") and read(ui)["registration"]==report["registration"]
                and execution["registration"]==ordinary and read(ordinary)["operation"]=="CHECK-P02"
                and read(ui)["candidate"]==candidate and read(ordinary)["candidate"]==candidate["sha256"]
                and register["registered_at"]<=read(ordinary)["created_at"] and read(ui)["ended_at"]<=execution["ended_at"])
    if count:
        sources=binding["window_sources"]
        if report["recalculator"]["path"]=="ops/verify_system_publication_audit_024.py":
            old_folder=RUN/"release-021/legacy-audit-restore/run-001"
            archived=[ref(old_folder/name) for name in ("protocol.json","execution.json")]
            require(all(p in sources for p in archived) and read(archived[1])["registration"]==archived[0] and
                    read(archived[0])["candidate"]==read(archived[1])["candidate"]==ref(RUN/"release-021/candidate/EAIEF-REF.zip"),
                    "Unbound earlier audit migration observation")
            sources=[p for p in sources if p not in archived]
        plans=[p for p in sources if Path(p["path"]).name=="protocol.json"]
        runs=[p for p in sources if Path(p["path"]).name in ("execution.json","end.json")]
        registered=[read(run).get("registration",read(run).get("registered")) for run in runs]
        linked=(len(plans)==len(runs)==count
                and min(plans,key=lambda p:datetime.fromisoformat(read(p)["registered_at"]))==report["registration"]
                and max(runs,key=lambda p:datetime.fromisoformat(read(p)["ended_at"]))==report["execution"]
                and len({p["sha256"] for p in plans})==count and sorted(p["sha256"] for p in plans)==sorted(p["sha256"] for p in registered)
                and all(read(p)["candidate"]==candidate for p in plans+runs))
    if report["recalculator"]["path"] in ("ops/verify_system_shard_completion.py","ops/verify_system_018_business.py","ops/verify_system_business_cards_024.py"):
        if "bounded_source" in execution:
            index=execution["bounded_source"]
            regimes=read(index)["fixed_and_free"]
        else:
            index=execution["fixed_and_free"] if "fixed_and_free" in execution else execution["inputs"]["bounded"]
            regimes={regime:data["current"] for regime,data in read(index)["source"].items()}
        linked=(index in binding["raw"] and set(regimes)=={"fixed","free"} and execution["candidate"]==candidate
                and read(index)["candidate"]==candidate and read(regimes["fixed"])["protocol"]==report["registration"]
                and all(run in binding["raw"] and read(read(run)["protocol"])["candidate"]==candidate
                        and read(read(run)["protocol"])["regime"]==regime and
                        len({worker["sha256"] for worker in read(run)["rows"]})==4 and
                        all(content(worker) for worker in read(run)["rows"]) for regime,run in regimes.items()))
    if not linked and report["recalculator"]["path"] in ("ops/verify_system_matrix_pair_016.py","ops/verify_system_matrix_pair_018.py","ops/verify_system_matrix_pair_024.py"):
        runs=[pin for pin in binding["raw"] if "/decision-matrix-" in pin["path"] and pin["path"].endswith("/result.json")
              and read(read(pin)["protocol"])["candidate"]==candidate]
        plans=[read(pin)["protocol"] for pin in runs]
        linked=(len(plans)==2 and report["registration"] in plans and report["execution"] in runs and
                all(pin in binding["raw"] and read(pin)["candidate"]==candidate for pin in plans) and
                {read(pin)["regime"] for pin in plans}=={"fixed","free"} and
                all(all(worker in binding["raw"] for worker in read(pin)["rows"]) for pin in runs))
    if not linked and report["recalculator"]["path"] in ("ops/verify_system_gate_regression.py","ops/verify_system_empty_observation.py"):
        seal = read(ref((ROOT/report["execution"]["path"]).parent/"result.json"))
        linked = (seal["protocol"]==report["registration"] and seal["execution"]==report["execution"]
                  and seal["raw"] in binding["raw"])
    require(not missing_times and linked,
            "Run times or protocol pin absent from original observations")
    times = [datetime.fromisoformat(t) for t in (binding["registered_at"],binding["started_at"],binding["ended_at"],report["reviewed_at"])]
    require(all(t.tzinfo for t in times) and times == sorted(times) and times[-1] <= datetime.now(timezone.utc),
            "Invalid preregistration, execution or review time")
    require(binding["data_origin"].upper() in ("SYNTHETIC","LICENSED_PUBLIC"), "Unqualified data source")
    if binding["data_origin"].upper() == "LICENSED_PUBLIC":
        content(binding["license"])
    require(bool(execution) and report["nodes"], "Missing execution or observations")
    for key, result in report["nodes"].items():
        require(key in nodes and nodes[key]["revision_policy"] == "generic_reference" and
                result["status"] in ("PASS","PARTIAL","FAIL") and result["criteria"], "Invalid reviewed node: " + key)
        if result["status"] == "PASS":
            criteria = old.requirements(nodes[key])
            require(result.get("criterion_sha256")==fingerprint(nodes[key]) and set(result.get("requirements",{}))==set(criteria),
                    "Incomplete coverage of the active acceptance criteria: "+key)
            for finding in result["requirements"].values():
                evidence = finding["evidence"]
                raw_index = evidence==report["execution"] and any(pin["sha256"].encode() in encoded(execution) for pin in binding["raw"])
                require(finding["status"]=="PASS" and finding["finding"].strip() and (evidence in binding["raw"] or raw_index),
                        "Missing first-hand observation for "+key)
    return report, candidate


def decisions_by_build(measurements):
    decisions = {}
    for m in sorted(measurements,key=lambda item:(datetime.fromisoformat(item["window"][1]),item["enrolled_at"])):
        build = m["candidate"]["sha256"]
        # A partial study adds coverage. Only a completed adverse or passing assessment
        # replaces an earlier determination on the same immutable product and baseline.
        if m["status"]!="PARTIAL" or decisions.get(build,{}).get("status") not in ("PASS","FAIL"):
            decisions[build]=m
    return decisions


def intervening_builds(certificate):
    parent=certificate["parent"]
    label=Path(parent["path"]).parent.parent.name
    if not re.fullmatch(r"release-\d{3}",label):
        return []
    versions=range(int(label[-3:])+1,certificate["release"])
    bridges=certificate.get("intermediate_builds",[])
    require(len(bridges)==len(versions),"Missing intermediate build and installation disposition")
    candidates=[]
    prior=parent
    for number,item in zip(versions,bridges):
        folder=RUN/f"release-{number:03d}"
        actual=ref(folder/"candidate/EAIEF-REF.zip")
        require(item["state"]=="REJECTED_INSTALLATION" and item["candidate"]==actual and item["prior_candidate"]==prior
                and item["impact"]==ref(folder/"impact.json"),"Unbound intermediate build")
        impact=read(item["impact"])
        refusal=read(item["failed_installation"])
        require(impact["candidate"]==actual and impact["parent"]==prior and refusal["candidate"]==actual
                and refusal["status"]=="REJECTED_INSTALLATION" and refusal["evidence"],"Missing observed installation failure")
        for witness in [refusal["recalculator"],*refusal["evidence"]]:
            content(witness)
        candidates.append(actual)
        prior=actual
    if bridges:
        impact=read(ref(RUN/f"release-{certificate['release']:03d}"/"impact.json"))
        require(certificate["build_parent"]==prior==impact["parent"] and impact["candidate"]==certificate["candidate"],
                "Repair build does not descend from the rejected intermediates")
    return candidates


def rejected_installations():
    result=[]
    for path in sorted((RUN/"review").glob("rejected-installation-*.json")):
        link=ref(path)
        report=read(link)
        number=f"{report['release']:03d}"
        folder=RUN/("release-"+number)
        require(path.name==f"rejected-installation-{number}.json" and report["revision"]==REVISION
                and report["candidate"]==ref(folder/"candidate/EAIEF-REF.zip")
                and report["status"]=="REJECTED_INSTALLATION","Incorrect failed installation subject")
        content(report["recalculator"])
        completed=[]
        for pin in report["evidence"]:
            content(pin)
            if Path(pin["path"]).name=="execution.json":
                observed=read(pin)
                require(observed["candidate"]==report["candidate"] and observed["registration"] in report["evidence"],
                        "Unbound installation failure")
                completed.append([observed["started_at"],observed["ended_at"]])
        require(completed,"Rejected installation has no original execution window")
        result.append(dict(release=number,candidate=report["candidate"],review=link,status=report["status"],windows=completed))
    return result


def installed_release(activation):
    primary = read(ref(old.RUN/"release-impact-013/impact.json"))["candidate"]
    installation = None
    parent = None
    registry=RUN/"review"
    releases=sorted(p for p in registry.glob("installed-reference-*.json") if re.fullmatch(r"installed-reference-\d{3}\.json",p.name))
    for release_review in [registry/"installed-reference.json",*releases]:
        if not release_review.is_file():
            continue
        name=release_review.name
        # Publish the already-installed successor as the comparison target once its impact
        # assessment is available. Tests of the successor enroll throughout the transition.
        number=name[-8:-5]
        if name!="installed-reference.json" and int(number)>18 and not (registry/("equivalence-"+number+".json")).exists():
            break
        installation = ref(release_review)
        release = read(installation)
        require(release["revision"]==REVISION and release["baseline"]==activation["candidate_sha256"]
                and release["status"]=="INSTALLED_REFERENCE" and release["evidence"], "Unverified installed reference")
        if name!="installed-reference.json":
            require(release["release"]==int(number) and release["parent"]==primary and
                    release["candidate"]==ref(RUN/("release-"+number)/"candidate/EAIEF-REF.zip"), "Installed release lineage mismatch")
            intervening_builds(release)
        for proof in [release["candidate"],release["installation"],release["recalculator"],*release["evidence"]]:
            content(proof)
        parent = primary
        primary = release["candidate"]
    return primary,parent,installation


def component_equivalence(activation,primary,parent,receipts):
    release_dir=Path(primary["path"]).parent.parent.name
    if not re.fullmatch(r"release-\d{3}",release_dir):
        return {}
    number=release_dir.removeprefix("release-")
    path = RUN/"review"/("equivalence-"+number+".json")
    if not path.exists():
        return {}
    qualified={}
    additional=sorted(p for p in path.parent.glob("equivalence-"+number+"-*.json")
                      if re.fullmatch(r"equivalence-\d{3}-\d{3}\.json",p.name))
    for statement in [path,*additional]:
        rows=review_equivalence(activation,primary,parent,receipts,statement,number)
        for key,row in rows.items():
            if key in qualified:
                first=qualified[key]
                require(all(first[k]==row[k] for k in ("equivalent_status","equivalent_from","review")),
                        "Conflicting supplementary equivalence for "+key)
            else:
                qualified[key]=row
    return qualified


def review_equivalence(activation,primary,parent,receipts,path,number):
    link = ref(path)
    report = read(link)
    require(report["revision"]==REVISION and report["baseline"]==activation["candidate_sha256"] and
            report["parent"]==parent and report["candidate"]==primary and
            report["installation"]==ref(RUN/"review"/("installed-reference-"+number+".json")), "Wrong equivalence subjects")
    content(report["recalculator"])
    for plan in report["original_plans"]:
        content(plan)
    for file,pin in report["external_pins"].items():
        content(dict(path=file,sha256=pin))
    qualified = {}
    from contextlib import ExitStack
    with ExitStack() as stack:
        archives={}
        digests={}
        subjects=[]
        rejected=[]
        current=primary
        while current:
            require(current not in subjects,"Circular installed release chain")
            subjects.append(current)
            archives[current["sha256"]]=stack.enter_context(ZipFile(io.BytesIO(content(current))))
            label=Path(current["path"]).parent.parent.name
            if not re.fullmatch(r"release-\d{3}",label):
                break
            cert=read(ref(RUN/"review"/("installed-reference-"+label[-3:]+".json")))
            require(cert["candidate"]==current,"Conflicting installed candidate")
            for bridge in reversed(intervening_builds(cert)):
                require(bridge not in subjects,"Circular intermediate build")
                subjects.append(bridge)
                rejected.append(bridge)
                archives[bridge["sha256"]]=stack.enter_context(ZipFile(io.BytesIO(content(bridge))))
            current=cert["parent"]
        def member_digest(build,member):
            key=(build["sha256"],member)
            if key not in digests:
                digests[key]=old.sha256(archives[key[0]].read(member)).hexdigest()
            return digests[key]
        for key,item in report["nodes"].items():
            original=read(item["review"])["run_binding"]["candidate"]
            require(original in subjects[1:] and original==item.get("source_candidate",original),"Original run outside installed lineage")
            if original in rejected and key in {"W13-T03","CHECK-P14","W12-T11","F3","F4"}:
                require(item.get("status","PASS")!="PASS","A rejected installation cannot establish deployment or release acceptance")
            builds=subjects[:subjects.index(original)+1]
            measured=decisions_by_build(receipts.get(key,[]))
            decision=measured.get(original["sha256"])
            require(item["finding"].strip() and item["components"], "Missing dependency closure for "+key)
            for member,pin in item["components"].items():
                require(all(member_digest(b,member)==pin for b in builds),
                        "Changed member claimed equivalent: "+member)
            if decision and decision["status"]==item.get("status","PASS") and decision["review"]["sha256"]==item["review"]["sha256"]:
                if any(measured.get(b["sha256"],{}).get("status") in ({"PASS","FAIL"}-{decision["status"]}) for b in builds[1:-1]):
                    continue
                if decision["status"]=="PASS":
                    require(decision["criterion_sha256"]==item["criterion_sha256"],"Changed acceptance criterion: "+key)
                qualified[key]=dict(equivalent_status=decision["status"],release_equivalence=link,equivalent_from=original,review=decision["review"],candidate=primary,
                                    scope=item["finding"],original_window=decision["window"])
    return qualified


def evaluate(activation):
    history = read(activation["previous_ledger"])
    review = read(activation["independent_review"])
    graph = decode((BASE/"dispatch/dag.json").read_bytes())
    nodes = {n["id"]:n for n in graph["nodes"]}
    primary,parent,installation = installed_release(activation)
    applications = decode((old.RUN/"admission/reference-admission.json").read_bytes())["rows"]
    require(nodes.keys() == history["nodes"].keys(), "Changed DAG population")
    receipts = {}
    for number, record in enumerate(sorted((QUEUE/"reviews").glob("*.json")),1):
        enrollment = decode(record.read_bytes())
        link = enrollment["review"]
        require(record.name == f'{number:06}-{fingerprint(enrollment)}.json', "Review journal sequence or digest mismatch")
        report, candidate = apply_review(link, activation, nodes)
        confirmation = decode((QUEUE/"recalculations"/(link["sha256"]+".json")).read_bytes())
        require(confirmation["assessment"] == link["sha256"] and confirmation["recalculator"] == report["recalculator"],
                "Incorrect independent calculation witness")
        for key, item in report["nodes"].items():
            receipts.setdefault(key,[]).append(dict(review=link, **item, candidate=candidate,enrolled_at=enrollment["enrolled_at"],
                                                    window=[report["run_binding"][name] for name in ("started_at","ended_at")]))
    equivalence = component_equivalence(activation,primary,parent,receipts)
    qualifications = {}
    qualification_path = RUN/"review/qualifications.json"
    if qualification_path.exists():
        qualification = ref(qualification_path)
        audits = read(qualification)
        require(audits["revision"] == REVISION and audits["candidate_sha256"] == activation["candidate_sha256"]
                and audits["previous_ledger"] == activation["previous_ledger"], "Wrong qualification review")
        content(audits["recalculator"])
        for key, item in audits["nodes"].items():
            prior = history["nodes"][key]
            pin = item["receipt"]
            observed = prior.get("assessed_scopes",{}).get(pin,prior)
            require(key.startswith("QUAL-I-") and (pin in prior.get("assessed_scopes",{}) or pin == prior.get("historical_receipt"))
                    and observed["state"] == "QUALIFICATION_OUTSIDE_WINDOW" and item["subject"] == observed["subject"]
                    and item["review"] == observed["review"] and item["criteria"], "Unbound original qualification")
            read(item["review"])
            subject = read(item["subject"])
            qualifications[key] = dict(qualification=qualification,original=pin,subject=item["subject"],candidate=subject["candidate"])
    slice_path = RUN/"review/historical-slice.json"
    if slice_path.exists():
        link = ref(slice_path)
        match = read(link)
        snapshot = history["nodes"]["RUN-F3"]["completed_run_ledger"]
        require(match["previous_ledger"] == activation["previous_ledger"] and match["snapshot"] == snapshot and
                match["candidate_sha256"] == activation["candidate_sha256"] and match["node"] == "F3-SLICE",
                "Historical pilot slice belongs to another pilot")
        content(match["recalculator"])
        original = read(snapshot)["nodes"]["F3-SLICE"]
        require(original["state"]=="ACCEPTED" and all(original[k]==match[k] for k in ("receipt","subject","review")),
                "Historical pilot slice evidence changed")
        qualifications["F3-SLICE"] = dict(qualification=link,original=match["receipt"],subject=match["subject"],
                                          candidate=read(match["subject"])["candidate"])
    values = {}
    extra = {k:[g["node"] for g in applications.get(k,{}).get("gaps",[]) if g.get("node")] for k in nodes}
    for key in TopologicalSorter({k:n["deps"]+extra[k] for k,n in nodes.items()}).static_order():
        n = nodes[key]
        prior = history["nodes"][key]
        parents = {p:values[p].get("receipt") for p in n["deps"]+extra[key]}
        waiting = [p for p,pin in parents.items() if not pin]
        row = dict(kind=n["kind"],level=n["level"],waiting_on=waiting)
        policy = n.get("execution_policy")
        if key in receipts:
            row["measurements"] = receipts[key]
            by_build = decisions_by_build(receipts[key])
            latest = {}
            for measurement in sorted(receipts[key],key=lambda m:(datetime.fromisoformat(m["window"][1]),m["enrolled_at"])):
                latest[measurement["candidate"]["sha256"]]=measurement
            row["latest_by_build"] = {p:{"status":v["status"],"review":v["review"]} for p,v in latest.items()}
            row["decision_by_build"] = {p:{"status":v["status"],"review":v["review"]} for p,v in by_build.items()}
            if key in review["reuse"]:
                row["accepted_history"] = dict(ledger=activation["previous_ledger"],receipt=review["reuse"][key])
        if n["revision_policy"] == "site_release":
            row["state"] = "DEFERRED_SITE"
        elif key in review["reuse"] and key not in receipts:
            require(prior["state"] in ("ACCEPTED","ACCEPTED_PRIOR_SCOPE") and
                    review["reuse"][key] == prior["receipt"] and policy != "automatic_admission",
                    "Historical reuse mismatch: " + key)
            row.update(state="ACCEPTED_PRIOR_SCOPE",previous=prior["receipt"],scope=prior.get("scope","Original test subject and its verified scope"),
                       waiting_on=[])
            for item in ("subject","review"):
                if item in prior:
                    row[item] = prior[item]
        elif waiting:
            row["state"] = "WAIT_DEPENDENCIES"
        elif policy == "automatic_admission":
            row.update(state="AUTO_ADMITTED",scope_id=n.get("scope_id"),operation=n["title"],requires_run_registration=True,
                       scope="Only for use in this baseline allows. Run successively binding the start and end of actual construction, data, judgement and automatic recording.")
        elif key in qualifications and key not in receipts:
            row.update(state="ACCEPTED_PRIOR_SCOPE",**qualifications[key])
        elif key in receipts:
            latest = by_build.get(primary["sha256"])
            if key in equivalence and (not latest or (latest["status"]=="PARTIAL" and equivalence[key]["equivalent_status"]!="PARTIAL")):
                status=equivalence[key]["equivalent_status"]
                row.update(state={"PASS":"ACCEPTED","FAIL":"MEASURED_FAILURE","PARTIAL":"PARTIAL_EVIDENCE"}[status],**equivalence[key])
            elif latest:
                row.update(state={"PASS":"ACCEPTED","FAIL":"MEASURED_FAILURE","PARTIAL":"PARTIAL_EVIDENCE"}[latest["status"]],
                           review=latest["review"],candidate=latest["candidate"])
            else:
                row.update(state="PARTIAL_EVIDENCE",needs_current_candidate_run=True,
                           scope="The other candidates were actually tested and were included in their trial range by version.")
        elif prior["state"] == "INCONCLUSIVE":
            row.update(state="PARTIAL_EVIDENCE",subject=prior["subject"],review=prior["review"])
        else:
            row["state"] = "READY"
        if row["state"] in ("AUTO_ADMITTED","ACCEPTED_PRIOR_SCOPE","ACCEPTED"):
            # Reused evidence carries its original dependency closure, not a new run on these parents.
            basis = {} if row["state"] == "ACCEPTED_PRIOR_SCOPE" else parents
            row["receipt"] = fingerprint([activation["candidate_sha256"],key,row,basis])
        values[key] = row
    cards = [c["id"] for c in decode((BASE/"tasks/session_cards.json").read_bytes())["tasks"]]
    remediation = registered_remediation()
    model_gate = None
    alternate_model = None
    capability_gate = None
    order_gate = None
    for entry in remediation:
        path=entry["review"]["path"]
        primary_model=bool(re.search(r"/remediation-\d{3}/review/overall-gate\.json$",path))
        capability=path.endswith("/model-capability/review/overall-gate.json")
        order_capability=path.endswith("/order-capability/review/overall-gate.json")
        if primary_model or capability or order_capability or path.endswith("/model-1p5/review/overall-gate.json"):
            result=read(entry["review"])
            lower={m:result["regimes"][m]["paired_ci95"][0] for m in ("fixed","free")}
            require(result["margin"]==-.05 and result["all_noninferior"]==all(v>=-.05 for v in lower.values()),
                    "Inconsistent two-budget qualification")
            measured=dict(candidate=result["candidate"],model_sha256=result["model_sha256"],review=entry["review"],replay=entry["replay"],
                          margin=result["margin"],lower_by_budget=lower,original_criterion_met=result["all_noninferior"])
            if primary_model:
                model_gate=measured
            elif capability:
                capability_gate=measured
            elif order_capability:
                order_gate=dict(measured,subject=result["descriptor"],development_eligible=result["development_eligible"])
            else:
                alternate_model=measured
        elif path.endswith("/order-capability/review/joint-disposition.json"):
            joint=read(entry["review"])
            require(order_gate is not None and order_gate["subject"]==joint["subject"] and order_gate["review"]==joint["original"],
                    "Order study must match its original candidate and receiver")
            order_gate.update(joint_review=entry["review"],formal_two_arm_pass=joint["formal_two_arm_pass"],
                              panels=joint["held_out"])
    priority = []
    business_report = None
    for study in remediation:
        for key in study["nodes"]:
            if values[key]["state"] in ("PARTIAL_EVIDENCE","MEASURED_FAILURE"):
                values[key].setdefault("remediation_reviews",[]).append(study["review"])
        if study["review"]["path"].endswith("/restated-business-recalculation.json") or (
                not business_report and study["review"]["path"].endswith("/original-business-recalculation.json")):
            business_report = study["review"]
    if business_report:
        outcome = read(business_report)
        for task,count in outcome["remaining_by_task"]:
            transitions = outcome["per_task"][task]
            priority.append(dict(task=task,failed=count,regressions=transitions.get("lost",0),
                                 repeated_failures=transitions.get("both_failed",0)))
        require(sum(x["failed"] for x in priority)==outcome["failed"] and
                all(x["failed"]==x["regressions"]+x["repeated_failures"] for x in priority),
                "Remediation priority does not reconcile to observed business failures")
    # Keep a shortest actual dependency path from F4 to each currently actionable or measured leaf.
    frontier={}
    paths=deque([["F4"]]);seen=set()
    while paths:
        path=paths.popleft();k=path[-1]
        if k in seen:continue
        seen.add(k)
        row=values[k]
        waiting=row.get("waiting_on",[])
        if waiting:
            paths.extend(path+[dep] for dep in sorted(waiting))
        elif row["state"] in ("PARTIAL_EVIDENCE","MEASURED_FAILURE","READY"):
            frontier[k]=dict(path=path,state=row["state"],review=row.get("review"))
    return dict(revision=REVISION,baseline=activation["candidate_sha256"],reference_candidate=primary,installation_review=installation,
                rejected_installations=rejected_installations(),comparisons=registered_comparisons(),remediation=remediation,
                retrieval_qualification=model_gate,alternative_model_qualification=alternate_model,
                capability_model_qualification=capability_gate,order_model_qualification=order_gate,
                f4_open_dependencies=frontier,
                business_remediation_basis=business_report,business_remediation_priority=priority,
                previous_ledger=activation["previous_ledger"],
                nodes=values,counts=dict(Counter(v["state"] for v in values.values())),
                card_counts=dict(Counter(values[k]["state"] for k in cards)),
                ready=[k for k,r in values.items() if r["state"]=="READY"],
                current_candidate_gaps=[k for k,r in values.items() if r.get("needs_current_candidate_run")],
                measured_open=[k for k,r in values.items() if r["state"] in ("MEASURED_FAILURE","PARTIAL_EVIDENCE")],
                decisions=[],awaiting_materials=[])


def registered_remediation(*, refresh=False):
    """Retain candidate-specific experiments and remaining scopes alongside formal DAG decisions."""
    entries = []
    base = RUN / "remediation-025"
    for name, file, verifier, nodes in (
        ("024 Key-by-Class Attribution", "review/cause-mapping.json", "verify_system_cause_mapping_025", ["TRIAL-I-EVALUATION"]),
        ("Review of the original work-order recovery score", "review/ac13-024-correction-impact.json", "verify_system_order_recovery_025", ["TRIAL-I-EVALUATION", "W12-B19"]),
        ("025 work order reassign and restore", "review/ac12-ac13-source-recalculation.json", "verify_system_order_followup_025", ["TRIAL-I-EVALUATION","W12-B18","W12-B19"]),
        ("025 New blind test questions double", "review/blind-recalculation.json", "verify_system_blind_quality_025", ["TRIAL-I-MODEL", "TRIAL-I-EVALUATION"]),
        ("025 separate weights of blind test questions and resource consumption", "model-size/review/independent-quality.json", "verify_system_size_quality_025", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("025 Original fixed budget per issue Recalculation", "review/original-fixed-recalculation.json", "verify_system_original_quality_025", ["TRIAL-I-EVALUATION"]),
        ("025 Original free budget per issue Recalculation", "review/original-free-recalculation.json", "verify_system_original_quality_025", ["TRIAL-I-EVALUATION"]),
        ("Report with Watermark Git Receive & Roll Back", "report-ci/independent-review.json", "verify_system_report_ci_025", ["W08-T03"]),
        ("Withdrawal and reauthorization of work orders", "source-write-boundary/independent-review.json", "verify_system_workorder_permissions_025", ["CHECK-P02"]),
        ("Specialized raw evidence-by-key count", "specialist-inventory/comparison.json", "system_specialist_reference_inventory_025", ["W12-B17","W12-A11"]),
        ("025, 026 Cold installation and closure", "review/remediation-installations.json", "verify_system_remediation_packages", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("025 Original Business Action Key-by-Key Start", "review/original-business-recalculation.json", "verify_system_remediation_business_025", ["TRIAL-I-EVALUATION"]),
        ("024 and 025 of AC-18 Revision of the original rating", "review/b24-rescored-024-025.json", "verify_system_b24_restatement_029", ["TRIAL-I-EVALUATION","W12-B24"]),
        ("025 Revision of original operations by AC-18 source record", "review/restated-business-recalculation.json", "verify_system_business_restatement_025", ["TRIAL-I-EVALUATION","W12-B24"]),
        ("025 Source information, proposals and results of the implementation of the four cards", "review/contract-evidence-coverage-025.json", "verify_system_contract_coverage_025", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("026 Group Ratios Recalculated", "../remediation-026/review/blind-recalculation.json", "verify_system_rate_quality_026", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("026 Original numbers recalculated by type", "../remediation-026/review/rate-pairs.json", "review_rate_pairs_026", ["TRIAL-I-EVALUATION"]),
        ("026 Independent source tables and model input for original quantities", "../remediation-026/review/independent-original-rates.json", "verify_system_original_rates_026", ["TRIAL-I-EVALUATION"]),
        ("027 values to be recalculated for new blind test questions", "../remediation-027/review/blind-recalculation.json", "verify_system_delivery_quality_027", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("027 Two mode cold installation", "../remediation-027/review/installation.json", "verify_system_fact_installation", ["TRIAL-I-MODEL"]),
        ("028 Two mode cold installation", "../remediation-028/review/installation.json", "verify_system_fact_installation", ["TRIAL-I-MODEL"]),
        ("028 Single-source and multi-source delivery originals and new blind test questions", "../remediation-028/review/blind-recalculation.json", "verify_system_sources_quality_028", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("025 against four inputs of the 028 common selection", "../remediation-028/review/ordinary-choice-compatibility.json", "verify_system_choice_compatibility_028", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("029 Original denial versus budget", "../remediation-029/original/budget-replay.json", "system_choice_budget_029", ["TRIAL-I-EVALUATION"]),
        ("029 Three original rejected cross-versions Recalculation", "../remediation-029/review/original-independent.json", "verify_system_budget_history_029", ["TRIAL-I-EVALUATION"]),
        ("029 New files and budget boundary blinding", "../remediation-029/review/blind-recalculation.json", "verify_system_budget_quality_029", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("029 Build member-by-construct and double mode cold installation", "../remediation-029/review/installation.json", "verify_system_install_receipts_029", ["TRIAL-I-MODEL"]),
        ("029 original scores on three original free-budget issues", "../remediation-029/free-scoring/business-recalculation.json", "verify_free_scoring_029", ["TRIAL-I-EVALUATION","W12-B24"]),
        ("029 Independent database of three free-budget originals Recalculation", "../remediation-029/review/b24-independent.json", "verify_system_b24_restatement_029", ["TRIAL-I-EVALUATION","W12-B24"]),
        ("029 in T01 Direct delivery productivity and decomposition at source", "../remediation-029/review/t01-direct-facts.json", "verify_system_t01_direct_facts_029", ["TRIAL-I-EVALUATION","W12-B01"]),
        ("029 Blinding of model recommendations on contracts, relationships and release status", "../remediation-029/source-retrieval/review/independent-quality.json", "verify_system_scope_quality_029", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("029 Reopening and delivering only withdrawal of source permission", "../remediation-029/source-retrieval/source-withdrawal/result.json", "verify_source_withdrawal_029", ["CHECK-P02","TRIAL-I-MODEL"]),
        ("029 Withdrawal of sources when a mandate is retained", "../remediation-029/source-retrieval/review/independent-source-withdrawal.json", "verify_system_source_withdrawal_029", ["CHECK-P02","TRIAL-I-MODEL"]),
        ("030 Return of 84 historical proposals from the original project entrance", "../remediation-030/review/legacy-engineering.json", "verify_system_engineering_compatibility_030", ["W08-T03","TRIAL-I-EVALUATION"]),
        ("030 Double-issue cloth, retest, change of target and withdrawal of source", "../remediation-030/review/engineering-retry.json", "verify_system_disposition_retries_030", ["W08-T03","CHECK-P02"]),
        ("030 Build list and two mode cold starters.", "../remediation-030/review/installation.json", "verify_system_install_receipts_030", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("030 Subjects of visible primary business disposal and independent blinding", "../remediation-030/review/independent-quality.json", "verify_system_disposition_quality_030", ["TRIAL-I-EVALUATION","CHECK-P02","W12-A02","W08-T03"]),
        ("029 Model contrasts with 030 explicit disposal", "../remediation-030/review/route-comparison.json", "compare_native_routes_030", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("030 Non-deficit programme-wide under both budgets", "../remediation-030/review/overall-gate.json", "verify_system_overall_gate_030", ["TRIAL-I-EVALUATION"]),
        ("030 Controlled text and source identifiers for all win-and-win issues", "../remediation-031/diagnosis/independent.json", "verify_retrieval_diagnosis_031", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("030 Issue-by-issue verification of original searchable evidence and missing information", "../remediation-031/diagnosis/source-coverage.json", "verify_retrieval_source_coverage_030", ["TRIAL-I-EVALUATION"]),
        ("030 Subscriptions Withdrawal of Permissions, Back-up and Receiver Files Recalculation", "../remediation-031/review/subscription-withdrawal.json", "verify_system_subscription_withdrawal_031", ["CHECK-P02","W08-T03"]),
        ("030 Subscription strategy implementation time and original rejection audit gap", "../remediation-031/review/subscription-policy.json", "verify_system_subscriber_policy_031", ["CHECK-P02"]),
        ("Original rejection of subscription to audit components and implementation time of strategy", "../remediation-031/review/subscriber-audit-component.json", "verify_system_subscriber_policy_031", ["CHECK-P02","W08-T03"]),
        ("Receivers of subscription cancellations while scheduled delivery takes place", "../remediation-031/review/subscriber-cancellation-overlap.json", "verify_system_subscriber_cancellation_overlap", ["CHECK-P02","W08-T03"]),
        ("Recovery after the subscription component dispatch process has been interrupted and the response has been lost", "../remediation-031/review/subscriber-component-restart.json", "verify_system_subscriber_component_restart", ["W08-T03"]),
        ("031 Original boundary and historical long input item by item Recalculation", "../remediation-031/budget/review.json", "verify_retrieval_budget_031", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("031 Install, browser reconnect and stop primary", "../remediation-031/review/installation.json", "verify_system_retrieval_install", ["TRIAL-I-MODEL"]),
        ("031 The original title under the two budget tranches is not poor.", "../remediation-031/review/overall-gate.json", "verify_system_retrieval_gate_031", ["TRIAL-I-EVALUATION"]),
        ("030 with 031 new blind test questions", "../remediation-031/review/blind-retrieval.json", "verify_system_retrieval_blind_031", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("031 Astronomer-by-key and new blind test questions", "../remediation-031/review/retrieval-transitions.json", "verify_retrieval_transitions", ["TRIAL-I-EVALUATION"]),
        ("032 Independent development and presentation protocols Recalculation", "../remediation-032/development/independent-review.json", "verify_retrieval_development_032", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("024 to 032 package-dependent verifications of original operations assessed", "../remediation-032/review/unchanged-operations.json", "verify_retrieval_unchanged_operations", ["W12-A02","W12-A11"]),
        ("032 Install, browser reconnect and stop primary", "../remediation-032/review/installation.json", "verify_system_retrieval_install", ["TRIAL-I-MODEL"]),
        ("032. Non-deficit under the original title of the two tranches of the budget", "../remediation-032/review/overall-gate.json", "verify_system_retrieval_gate_032", ["TRIAL-I-EVALUATION"]),
        ("032 Historical budget boundary and long input return", "../remediation-032/budget/review.json", "verify_retrieval_budget_032", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("032 Last round of blind test questions", "../remediation-032/review/blind-regression.json", "verify_system_retrieval_blind_032", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("032 Pre-seal Save New blind test questions and near-intensity input Recalculation", "../remediation-032/review/blind-fresh.json", "verify_system_retrieval_blind_032", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("032 Key-by-key transfer and new blind test questions", "../remediation-032/review/retrieval-transitions.json", "verify_retrieval_transitions", ["TRIAL-I-EVALUATION"]),
        ("Visible structured fact projection development test", "../remediation-032/typed-projection-study/independent-review.json", "verify_typed_projection_032", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Coverage of explicit de facto contracts to original material", "../remediation-032/typed-projection-study/original-source-coverage.json", "verify_typed_projection_coverage_032", ["TRIAL-I-EVALUATION"]),
        ("033 Six without loss displays byte consistency for old inputs", "../remediation-033/review/renderer-contract.json", "verify_retrieval_layouts_033", ["TRIAL-I-MODEL"]),
        ("033 Subscription component merge, install and stop", "../remediation-033/review/installation.json", "verify_retrieval_integration_033", ["TRIAL-I-MODEL","W08-T03"]),
        ("033 Normal access and actual dependency of subscription components merged", "../remediation-033/review/subscriber-ordinary.json", "verify_system_subscriber_integration_033", ["CHECK-P02","W08-T03"]),
        ("033 Process aborted to merge subscription components", "../remediation-033/review/subscriber-integration.json", "verify_system_subscriber_integrated_recovery_033", ["W08-T03"]),
        ("033 Recalculation of source field index on independent development set", "../remediation-033/field-index-development/independent-review.json", "verify_retrieval_field_index_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Independent comparison of 1.5B weights with both arms", "../remediation-033/model-1p5/review/overall-gate.json", "verify_system_weight_gate_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Two-weight words, actual testing, resources and permissions", "../remediation-033/model-1p5/review/cost.json", "verify_retrieval_model_cost_033", ["TRIAL-I-MODEL"]),
        ("033 of 1.5B New blind test questions for model objects", "../remediation-033/model-1p5/review/blind-fresh.json", "verify_system_weight_blind_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Origin context physical slots and authorized metronological boundaries", "../remediation-033/native-context-slot/attempt-002/independent-review.json", "verify_native_context_slot_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Installable reference host configuration and actual authorized access", "../remediation-033/native-context-slot/installable/independent-review.json", "verify_installable_choice_host_033", ["TRIAL-I-MODEL"]),
        ("030 to 033 Actual model retrospect and rendering bytes", "../remediation-033/literal-030/review/historical-native-fidelity.json", "verify_system_historical_native_bytes_030", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("030 Thesis, Restatement and Non-Perfect Threshold of Word Transmission", "../remediation-033/literal-030/review/overall-gate.json", "verify_system_literal_gate_030", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("030 A blind audition for a brand new source format for text-transmitting bystanders", "../remediation-033/literal-030/review/blind-fresh.json", "verify_system_literal_blind_030", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Six available capacity under two actual subwords", "../remediation-033/literal-layout-capacity/review.json", "verify_literal_layout_capacity_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Return of the original budget boundary and long input", "../remediation-033/budget/review.json", "verify_retrieval_budget_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 2nd tranche of the budget, acceptance and inspection standards against 031 original inputs", "../remediation-033/review/overall-gate.json", "verify_system_retrieval_gate_033", ["TRIAL-I-EVALUATION"]),
        ("033 for 032 at first sight blind test questions return", "../remediation-033/review/blind-regression.json", "verify_system_retrieval_blind_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 New Sealed Save Operation & Nearest Inputs", "../remediation-033/review/blind-fresh.json", "verify_system_retrieval_blind_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("033 Standard acceptance decisions, original key fixes and blind test questions performance", "../remediation-033/review/outcome.json", "verify_retrieval_integration_033", ["TRIAL-I-EVALUATION"]),
        ("033 Retrieval, problem location and annotated key-by-key control", "../remediation-033/envelope-diagnosis/review.json", "verify_system_retrieval_envelope_033", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Text-to-face original mission, long records and withdrawal permissions", "../remediation-033/framed-literal-development/review/independent-admission.json", "verify_merge_historical_admission", ["TRIAL-I-MODEL"]),
        ("Original diction, long record and withdrawal of permissions", "../remediation-033/dictionary-literal-development/review/independent-admission.json", "verify_merge_historical_admission", ["TRIAL-I-MODEL"]),
        ("034 Cold installation and local reference host", "../remediation-034/review/installation.json", "verify_retrieval_integration_034", ["TRIAL-I-MODEL","W08-T03"]),
        ("034 2-storey business acceptance standards and bytes receipt", "../remediation-034/review/overall-gate.json", "verify_system_retrieval_gate_034", ["TRIAL-I-EVALUATION"]),
        ("034 First sights, blind test questions and authentic and authorized usages", "../remediation-034/review/blind-fresh.json", "verify_system_merge_blind_034", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("034 Existing service delivery, long input, withdrawal of permission, and birth resonance", "../remediation-034/review/historical-admission.json", "verify_system_merge_historical_034", ["TRIAL-I-MODEL","CHECK-P02"]),
        ("034 Project results and title business acceptance criteria", "../remediation-034/review/outcome.json", "verify_retrieval_disposition_034", ["TRIAL-I-EVALUATION"]),
        ("Only two development sets that exchange problems against the sequence of information", "../remediation-034/block-order-development/review.json", "verify_block_order_035", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("035 Cold installation, dual mode integrity and homeowners", "../remediation-035/review/installation.json", "verify_reference_host_manifest_035", ["TRIAL-I-MODEL","W08-T03"]),
        ("035 Installed Amended Two-Packet Theme", "../remediation-035/review/overall-gate.json", "verify_reference_gate_035", ["TRIAL-I-EVALUATION"]),
        ("035 Installation changes and 034 Reusable range of new blind evidence", "../remediation-035/review/blind-reuse-034.json", "verify_blind_reuse_035", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036 Two cold installation, operation and shutdown", "../remediation-036/review/installation.json", "verify_system_retrieval_install", ["TRIAL-I-MODEL","W08-T03"]),
        ("036 History admission, actual budget and withdrawal", "../remediation-036/review/historical-admission.json", "verify_historical_admission_036", ["TRIAL-I-MODEL","CHECK-P02"]),
        ("036 Overall acceptance and inspection standards under the two budget tranches", "../remediation-036/review/overall-gate.json", "verify_system_retrieval_gate_036", ["TRIAL-I-EVALUATION"]),
        ("036 Business first-hand after change of sequence of information", "../remediation-036/review/blind-fresh.json", "verify_system_business_order_blind_036", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036 Original loss key, residual degradation and acceptance criteria for blind test questions", "../remediation-036/review/outcome.json", "verify_retrieval_disposition_036", ["TRIAL-I-EVALUATION"]),
        ("Default development portal retreat and workspace development, two historical views", "../remediation-036/review/workspace-rollback.json", "verify_workspace_rollback_036", ["TRIAL-I-MODEL"]),
        ("035 Astronomer and 033 Large weight Actual test Key-by-Key equivalent verification", "../remediation-036/weight-applicability/input-equivalence.json", "reconcile_cached_weight_035", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036 and then eight unsolved latest evidence and shortcomings of nodes", "../remediation-036/review/open-node-inventory.json", "verify_open_node_inventory_036", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11"]),
        ("035 Scope of operation information on damaged keys and position of cut-off", "../remediation-037/source-row-diagnosis/business-source-coverage.json", "verify_harm_business_sources_037", ["TRIAL-I-EVALUATION"]),
        ("035 Damaged Keys Line by Source", "../remediation-037/source-row-diagnosis/review.json", "verify_source_row_diagnosis_037", ["TRIAL-I-EVALUATION"]),
        ("035 Separation test and independent development of source tags", "../remediation-037/source-locator/review.json", "verify_source_locator_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("037 Original non-deficit, two series on the same subject", "../remediation-037/review/overall-gate.json", "verify_system_retrieval_gate_037", ["TRIAL-I-EVALUATION"]),
        ("037 Independent recalculation of two types of cold installation and clean-up", "../remediation-037/review/installation.json", "verify_system_locator_install_037", ["TRIAL-I-MODEL"]),
        ("037 and 035 slide-by-key migration of 72", "../remediation-037/review/original-transitions.json", "verify_original_transitions_037", ["TRIAL-I-EVALUATION"]),
        ("037 Historical budget and withdrawal of 41 original mandates", "../remediation-037/review/historical-admission.json", "verify_historical_admission_037", ["CHECK-P02","TRIAL-I-MODEL"]),
        ("035 paired with 037 in group of new blind test questions", "../remediation-037/rendering/review/blind-fresh.json", "verify_retrieval_transfer_037", ["TRIAL-I-EVALUATION"]),
        ("035 Retrometry of 7B weights combined with independent records", "../remediation-037/model-capability/review/overall-gate.json", "verify_capability_gate_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("7B independent new weights", "../remediation-037/model-capability/review/blind-fresh.json", "verify_retrieval_transfer_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("7B Two-arm qualification for an independent model object", "../remediation-037/model-capability/review/two-arm-qualification.json", "verify_capability_subqualification_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("7B Retrieval gain and loss factor", "../remediation-037/model-capability/attribution/independent-review.json", "verify_capability_attribution_037", ["TRIAL-I-EVALUATION"]),
        ("Pair check of answer positions and lengths in original and 7B new blind test questions", "../remediation-037/node-work/choice-position/paired-panel-comparison.json", "verify_choice_position_comparison_037", ["TRIAL-I-EVALUATION"]),
        ("037 Development, title and blind test questions by key-by-key disposal", "../remediation-037/rendering/review/disposition.json", "verify_retrieval_disposition_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("035 Key-by-key disposal with 7B separate qualification", "../remediation-037/model-capability/review/disposition.json", "verify_retrieval_disposition_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Integer between original and new blind test questions", "../remediation-037/review/paired-budgets.json", "verify_paired_budgets_037", ["TRIAL-I-EVALUATION"]),
        ("038 Development screening of air value, operational data boundaries, identity and counter-fact", "../remediation-038/record-boundary/review.json", "verify_record_boundary_038", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("039 Develop a filter for the application of evidence on 7B", "../remediation-039/evidence-scope/review.json", "verify_evidence_scope_039", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("035/7B Cross-checking information, order and description of score-outs in original title", "../remediation-040/layout/review.json", "verify_capability_layout_040", ["TRIAL-I-EVALUATION"]),
        ("7B Single factor change development filter on two-legged original points and scores", "../remediation-040/layout/development-selection.json", "qualify_layout_screen_040", ["TRIAL-I-EVALUATION"]),
        ("035 Can source metadata prove the relationship between operation, object and version", "../remediation-040/context-metadata/independent-review.json", "verify_context_discriminator_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036 Independently developed filters with 7B weights", "../remediation-040/order-capability/development/review.json", "verify_order_development_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("24 for 036/7B without reference to the same weight", "../remediation-040/order-capability/review/overall-gate.json", "verify_order_capability_gate_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036/7B permit to dispose of blind rolls", "../remediation-040/order-capability/transfer/review/blind-fresh.json", "verify_order_transfer_040", ["TRIAL-I-EVALUATION"]),
        ("036/7B Independent diagnosis of homogeneity, different objects and missing certificates", "../remediation-040/identity-transfer/review/identity-adapter-receipt.json", "verify_identity_transfer_adapter_040", ["TRIAL-I-EVALUATION"]),
        ("036/7B original and independent blind test questions item by item recalculation", "../remediation-040/order-capability/review/joint-disposition.json", "verify_order_disposition_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036/7B Complete 14 Variants, pre-checking of two budget inputs", "../remediation-040/order-capability/matrix/design-review.json", "verify_order_matrix_preflight_040", ["TRIAL-I-EVALUATION"]),
        ("036/7B Full Matrix Automission Actual Test at Technical Interruption", "../remediation-040/order-capability/matrix/admission-hold.json", "verify_order_matrix_guard_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("035/7B Enable single-line JSON-by-key comparison when maintaining a genuine source identifier", "../remediation-040/serialized-source/review.json", "verify_serialized_source_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("A byte comparison of the same empty title when replacing the source identifier only", "../remediation-040/serialized-source/empty-locator-pairs.json", "verify_serialized_empty_pairs_040", ["TRIAL-I-EVALUATION"]),
        ("035/7B All 288 original entry source identification", "../remediation-040/serialized-source/original-locator-inventory.json", "verify_original_locator_inventory_040", ["TRIAL-I-EVALUATION"]),
        ("Blind test questions and the same orientation of another final object", "../remediation-040/identity-transfer/review/identity-distractor-agreement.json", "inspect_identity_disagreements_040", ["TRIAL-I-EVALUATION"]),
        ("036 Real Identity Map, Source Digest Tie to Common Selection Authorization Verification", "../remediation-040/identity-catalog-binding/independent-review.json", "verify_identity_catalog_binding_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Formal Relation double-end references, SDK and approved search evidence", "../remediation-040/identity-catalog-binding/typed-surface-review.json", "verify_identity_typed_surface_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036/7B Drafts of civil test questions and cross-references to another final subject", "../remediation-040/identity-factor/independent-review.json", "verify_identity_factor_040", ["TRIAL-I-EVALUATION"]),
        ("Single row JSON with contrasting new industry development and fixed input verification", "../remediation-040/serialized-source/development/input-review.json", "verify_serialized_development_inputs_040", ["TRIAL-I-EVALUATION"]),
        ("Single line JSON's new business issues, fallbacks and real-source readings.", "../remediation-040/serialized-source/development/review.json", "verify_serialized_development_suffix_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Single-line JSON new industry screening disposal and candidate status", "../remediation-040/serialized-source/development/disposition.json", "verify_serialized_development_disposition_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("GitHub Double Relationship with the source code, license and blocked filtered by an article record", "../remediation-041/row-index/upstream-review.json", "verify_open_source_matches_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Revert the object boundaries, line numbers and full original of the index in the same line", "../remediation-041/row-index/structural-review.json", "verify_line_index_contract_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("036 All retrogressive keys and source identification interventions by article", "../remediation-041/row-index/original-causes.json", "verify_original_case_causes_041", ["TRIAL-I-EVALUATION"]),
        ("024 Words I/O independently verified by document and process after legitimate old versions read and restored", "../remediation-041/legacy-file-trace/independent-review.json", "verify_legacy_file_trace_041", ["W12-A02"]),
        ("Claude Code 2.1.273 Four internals C1 Operation, handover and actual receipt records", "../remediation-041/claude-protocol/003/receiver-review.json", "verify_claude_receiver_041", ["W11-T03"]),
        ("Claude Code retrys, Codex continues with the actual handover from the same receiver.", "../remediation-041/cross-host-handoff/audited-review.json", "verify_cross_host_meta_041", ["W11-T03"]),
        ("024 Two clients have the same account extension, narrow permissions and ability to switch after transmission", "../remediation-041/host-epoch/001/independent-review.json", "verify_host_epoch_041", ["TRIAL-I-MODEL","W11-T03"]),
        ("041 Real mandate for reconstruction and primary return in line-by-line index", "../remediation-041/original/replay-receipt.json", "replay_line_index_review_041", ["TRIAL-I-EVALUATION"]),
        ("041 Return and bind review on 24 issues previously exposed to false identification", "../remediation-041/identity-regression/audited-review.json", "verify_identity_index_tenant_041", ["TRIAL-I-EVALUATION"]),
        ("041 peer-to-peer hit, missing and draft-by-issue comparison", "../remediation-041/identity-regression/meaning-review.json", "verify_identity_index_meaning_041", ["TRIAL-I-EVALUATION"]),
        ("041 line-by-line indexed new blind test questions with two budgets", "../remediation-041/blind/replay-receipt.json", "replay_line_index_review_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("041 Recalculation of title, return of identity and new blind test questions", "../remediation-041/row-index/joint-review.json", "verify_line_trial_disposition_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("Guardrails Real Output Interception and Old Identity-by-Assessment Comparison", "../remediation-042/post-generation/upstream-guardrails/review.json", "upstream_guardrails_042", ["TRIAL-I-EVALUATION"]),
        ("042 Independent amendment of misallocation, rejection, withdrawal and interruption of callers ' exports", "../remediation-042/post-generation/independent-delivery-review/review.json", "independent_delivery_042", ["TRIAL-I-EVALUATION"]),
        ("042 Verify the results of the caller of the component in the original two tranches before delivery", "../remediation-042/post-generation/original-replay/001/independent-review.json", "verify_claim_original_042", ["TRIAL-I-EVALUATION"]),
        ("042 Revalidation before delivery on two renderings of failed old identity and effective comparison", "../remediation-042/post-generation/identity-replay/001/independent-review.json", "verify_claim_replay_042", ["TRIAL-I-EVALUATION"]),
        ("042 Delivery of two cold start-up, browser reading back and process exit from the test package", "../remediation-042/post-generation/installation/independent-review.json", "verify_claim_install_042", ["TRIAL-I-MODEL"]),
        ("042 Corrected delivery verification after final review or withdrawal of authorization during normal model calls", "../remediation-042/post-generation/retirement/review.json", "verify_delivery_retirement_042", ["TRIAL-I-EVALUATION"]),
        ("042 Re-run correction, authorization to recover and stabilization of another completely new installation", "../remediation-042/post-generation/retirement/replay-review.json", "verify_delivery_retirement_042", ["TRIAL-I-EVALUATION"]),
        ("Miscalculation of mixed information, conservative retreat and double-budget request validation", "../remediation-042/format-boundary/review.json", "atomic_format_boundary_042", ["TRIAL-I-EVALUATION"]),
        ("Backsliding back two sets of original key-by-key results on known identities recalculated", "../remediation-042/format-boundary/known-identity-review.json", "score_format_boundary_042", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Revert the original upstream SourceCheck source, original test and word-for-word comparison", "../remediation-043/claim-lifecycle/upstream/review.json", "sourcecheck_043", ["TRIAL-I-EVALUATION"]),
        ("043 Status of final review, effective time, notice of time and delivery of new and old packages", "../remediation-043/claim-lifecycle/independent/review.json", "claim_lifecycle_043", ["TRIAL-I-EVALUATION"]),
        ("043 Delivery to verify a key-by-key request for the same 14B known identity", "../remediation-043/claim-lifecycle/identity-14b-replay/review.json", "claim_identity_14b_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Withdrawal of the double-budget return on the original title and identity 041", "../remediation-043/claim-lifecycle/history-review.json", "verify_claim_lifecycle_history_043", ["TRIAL-I-EVALUATION"]),
        ("043 Withdrawal of two cold start-up and browser readings of the modified package", "../remediation-043/claim-lifecycle/installation/independent-review.json", "verify_claim_lifecycle_install_043", ["TRIAL-I-MODEL"]),
        ("043 Withdraw revision integrated into internal development mainline, old source code bound word for word with package", "../remediation-043/claim-lifecycle/development-merge.json", "verify_claim_source_integration_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("042 Retain the original origin boundary, dual location and original input verification, article by article", "../remediation-042/input-review.json", "verify_atomic_inputs_042", ["TRIAL-I-EVALUATION"]),
        ("042 Retaliation of article-by-article entry of original title equivalents to original threshold", "../remediation-042/original-review.json", "verify_atomic_original_042", ["TRIAL-I-EVALUATION"]),
        ("042 Original results and blindness on the old identity issue article by article", "../remediation-042/review.json", "verify_atomic_gate_042", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("042 Bi-budget results of article by article on the new trade issue of independent sealed preservation", "../remediation-042/transfer/independent-review.json", "verify_atomic_transfer_042", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("042 Original records of the first edition of the initial rating of the new blind test questions (source field calibration corrected)", "../remediation-042/post-generation-transfer/independent-review.json", "verify_claim_delivery_transfer_042", ["TRIAL-I-EVALUATION"]),
        ("042 The original answers, collections and valid examples of new blind test questions from the original line of origin", "../remediation-042/post-generation-transfer/receipt-contract-review.json", "verify_claim_contract_transfer_042", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Recalculation of the collection and source line on the fixed question(s) before the same thing", "../remediation-043/claim-lifecycle/transfer-replay-001/receipt-contract-review.json", "verify_claim_contract_transfer_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Retrieving the actual upstream source code and synchronized, step-by-step tests", "../remediation-043/retrieval-projection/upstream-langchain/report.json", "projection_upstream_043", ["TRIAL-I-EVALUATION"]),
        ("Two open-source contrasts between the original response to the same search gap and the delivery intercept", "../remediation-043/research-practice/paired-research.json", "verify_two_stage_research_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("024 The bytes of requests actually sent before withdrawal, the text in the model and the authorization to revise the key-by-key record", "../remediation-043/prior-disclosures/independent-review.json", "verify_prior_disclosure_043", ["CHECK-P02","W12-B17","W12-A11"]),
        ("Registered client checking account numbers and vendor limits in ISsolated configuration", "../remediation-043/offline-account/002/independent-review.json", "observe_account_limits_043", ["TRIAL-I-MODEL","W11-T03"]),
        ("043 Independent projection content compatible, double budget location and authorized read-back", "../remediation-043/retrieval-projection/preflight/review.json", "projection_preflight_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Independent line projectors' original answers in development filters, valid examples and errors", "../remediation-043/retrieval-projection/development/review.json", "projection_development_043", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("043 Retrieval of unknown source notes and 288 original requests for key-by-key equivalents", "../remediation-043/retrieval-projection/strict-source/review.json", "projection_strict_043", ["TRIAL-I-EVALUATION"]),
        ("Synthesizing watermark by local DFS writing, rereading after service restart and recalculating by Delta", "../remediation-042/onelake-protocol/002/independent-review.json", "verify_onelake_protocol_042", ["W08-T03"]),
        ("Two fractions, vocabulary and complete input matrix for independent 14B test object", "../remediation-041/weight-comparison/supply-review.json", "verify_weight_trial_041", ["TRIAL-I-MODEL"]),
        ("14B All 2016 Logic Keys Actual Original Words and Input Reductions", "../remediation-040/model-14b/matrix-native-tokenizer/review.json", "token_matrix_14b_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("14B Full and non-research results and issue-by-issue changes in the two original files", "../remediation-040/model-14b/original/review.json", "original_14b_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("The same old question is from 7B to 14B. Retrieval degradation, gain and common error", "../remediation-040/model-14b/original/paired-effects.json", "effects_14b_041", ["TRIAL-I-EVALUATION"]),
        ("036/14B New blind test questions pair Recalculation", "../remediation-041/weight-comparison/native-review.json", "verify_weight_trial_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("14B Recalculation of conditions for miscalculation of old identity and key-by-key review", "../remediation-041/identity-14b/review.json", "verify_known_identity_14b_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION"]),
        ("024 Reapproval of members, records and B17 by key", "../remediation-041/specialist-equivalence/review.json", "verify_specialist_equivalence_041", ["CHECK-P02","W12-B17","W12-A02","W12-A11"]),
        ("Watermark Differences, Extension of Dissemination to Actual dbt Test from Hosting CI", "../remediation-037/node-work/buildbot/run/002/propagation-dbt-review.json", "verify_ci_propagation_039", ["W08-T03"]),
        ("024 Local policy for authorized readable paths P95 and 84 Original Key", "../remediation-039/policy-read-024/independent-review.json", "verify_authorized_policy_039", ["CHECK-P02","W12-A11"]),
        ("024 Windows Actual I/O and Modular Validation for valid old packages read-only restored", "../remediation-040/legacy-os-audit/independent-review.json", "verify_legacy_os_io_040", ["W12-A02"]),
        ("Codex smoked and officially running three historical program versions", "../remediation-039/codex-mcp/smoke/001/retained-inputs.json", "verify_codex_smoke_history_039", ["W11-T03"]),
        ("037 Test subjects with eight F4 relying lists of evidence", "../remediation-037/review/open-node-inventory.json", "verify_isolation_frontier_037", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11"]),
        ("Eight F4 technology dependent follow-up, actual testing, and corresponding objects", "../remediation-040/review/open-node-inventory.json", "verify_frontier_followthrough_040", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11"]),
        ("041 Physical testing of eight F4 technology dependents, re-use of evidence and remaining conditions", "../remediation-041/review/open-node-inventory.json", "verify_frontier_followthrough_041", ["TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11"]),
        ("Reusable evidence for eight unresolved nodes and remaining conditions", "../remediation-033/review/open-node-inventory.json", "verify_system_open_node_inventory_033",
         ["TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11"]),
    ):
        path = (base / file).resolve()
        if not path.exists():
            continue
        report = ref(path)
        body = read(report)
        code=ref(RUN/RESEARCH_CHECKERS[verifier] if verifier in RESEARCH_CHECKERS else ROOT/"ops"/(verifier+".py"))
        checkers = (body.get("program"), body.get("recalculator"), body.get("checker"),body.get("verifier"))
        if verifier=="verify_capability_subqualification_037":
            checkers=(body.get("independent_verifier"),)
        if verifier=="score_format_boundary_042":
            checkers=(read(body["scoring_protocol"])["scorer"],)
        if verifier=="verify_identity_transfer_adapter_040":
            mapping=read(body["binding"])
            require(read(body["result"])["program"]==mapping["original_scorer"], "Identity transfer scorer differs from its frozen registration")
            checkers=(mapping["adapter"],)
        if verifier=="verify_identity_index_tenant_041":
            mapping=read(body["addendum"])
            require(read(body["assessment"])["program"]==mapping["frozen_scorer"],"Identity regression scorer differs from its as-run binding")
            checkers=(mapping["program"],)
        if verifier=="replay_line_index_review_041":
            mapping=read(body["binding"])
            require(read(body["result"])["program"]==mapping["scorer"],"Line-index study scorer differs from its as-run binding")
            checkers=(mapping["program"],)
        if verifier == "verify_literal_layout_capacity_033":
            checkers = (read(body["registration"])["program"],)
        require(code in checkers, "Remediation checker changed: " + name)
        witness = QUEUE / "recalculations" / ("remediation-" + report["sha256"] + ".json")
        if refresh and not witness.exists():
            script = "import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')"
            args = ["free"] if file == "review/original-free-recalculation.json" else []
            if verifier=="verify_delivery_retirement_042" and path.name=="replay-review.json":
                args=["replay.json","replay-review.json"]
            if verifier=="original_14b_041":
                args=["original"]
            if verifier in ("projection_preflight_043","projection_development_043"):
                args=[path.parent.name]
            if verifier=="replay_line_index_review_041":
                args=[path.parent.name]
            if verifier=="verify_weight_trial_041" and path.name=="supply-review.json":
                args=["supply"]
            if verifier in ("verify_host_epoch_041","verify_claim_original_042","verify_claim_replay_042","verify_onelake_protocol_042"):
                args=[path.parent.name]
            if verifier in ("verify_retrieval_transfer_037","verify_retrieval_disposition_037"):
                args=[path.parent.parent.name]
            if verifier=="verify_system_locator_install_037":
                args=["037"]
            if verifier == "system_choice_budget_029":
                args = ["verify"]
            if verifier in ("verify_system_fact_installation","verify_system_retrieval_install","verify_retrieval_transitions"):
                args = [body["version"]]
            if verifier in ("verify_system_retrieval_blind_032","verify_system_retrieval_blind_033"):
                args = [path.stem.removeprefix("blind-")]
            if verifier in ("verify_retrieval_integration_033","verify_retrieval_integration_034"):
                args = [path.stem]
            if verifier=="verify_merge_historical_admission":
                args = [str(path.parent.parent)]
                if path.parent.parent.name=="dictionary-literal-development":
                    decoder=ROOT/"ops/verify_dictionary_admission_034.py"
                    require(body["parser"]==ref(decoder),"Dictionary replay decoder changed")
                    script="import sys;sys.path.insert(0,sys.argv[1]);from verify_dictionary_admission_034 import parse,verify;print(verify(sys.argv[3],parse))"
            if verifier=="verify_system_subscriber_integration_033":
                script="import sys;sys.path.insert(0,sys.argv[1]);from verify_system_subscriber_integration_033 import ordinary;print(ordinary())"
            process = subprocess.run([sys.executable,"-I","-B","-X","utf8","-c",script,str(ROOT/"ops"),str(ROOT/code["path"]),*args],
                                     cwd=ROOT,capture_output=True,timeout=480)
            require(process.returncode==0 and ref(path)==report and report["sha256"].encode() in process.stdout,
                    "Independent remediation replay failed: " + name + " " + process.stderr[-600:].decode("utf8","replace"))
            frozen_file(witness, encoded(dict(report=report, verifier=code, replayed_at=stamp())))
        if witness.exists():
            verified = read(ref(witness))
            require(verified["report"]==report and verified["verifier"]==code, "Unbound remediation replay")
            entries.append(dict(name=name, nodes=nodes, review=report, replay=ref(witness)))
    return entries


def registered_comparisons(*,refresh=False):
    studies=[]
    for name,program,label in (("position-quality-024","verify_system_position_quality","option rotation blind review"),
                               ("weight-quality-024","verify_system_weight_quality_024","two groups local weight blind evaluation")):
        path=RUN/"review"/(name+".json")
        if not path.is_file():
            continue
        link=ref(path)
        report=read(link)
        plan=read(report["registration"])
        seal=report.get("sealed") or report["execution"]
        execution=read(seal)
        require(report["recalculator"]==ref(ROOT/"ops"/(program+".py")) and
                report["candidate"]==plan["candidate"]==execution["candidate"] and
                execution["registration"]==report["registration"] and len(execution["raw"])==72 and
                plan["registered_at"]<=execution["started_at"]<=execution["ended_at"],
                "Unbound independent model comparison")
        for pin in (plan["method"],plan["public"],plan["commitment"],report["candidate"],*execution["raw"]):
            content(pin)
        supported=report.get("improvement_supported",report.get("large_advantage_supported"))
        require(type(supported) is bool,"Comparison lacks a measured decision")
        witness=QUEUE/"recalculations"/(link["sha256"]+".json")
        if refresh and not witness.exists():
            frozen_file(witness,encoded(replay(link,report)))
        if not witness.exists():
            continue
        verified=read(ref(witness))
        require(verified["assessment"]==link["sha256"] and verified["recalculator"]==report["recalculator"],
                "Wrong comparison replay receipt")
        studies.append(dict(name=label,nodes=["TRIAL-I-EVALUATION","W12-T04"],candidate=plan["candidate"],
            plan=report["registration"],measurement=seal,review=link,replay=ref(witness),method=plan["method"],
            window=[execution["started_at"],execution["ended_at"]],improvement_supported=supported))
    return studies


def render():
    pointer = decode((QUEUE/"current.json").read_bytes())
    ledger = read(pointer["ledger"])
    def link(obj,label):
        path = quote(Path(os.path.relpath(ROOT/obj["path"], PAGE)).as_posix(),safe="/")
        return '<a href="'+path+'">'+escape(label)+'</a>'
    historical = read(ledger["previous_ledger"])["nodes"]
    items = []
    for key,v in ledger["nodes"].items():
        refs = [link(v[k],caption) for k,caption in (("review","Review"),("subject","Subject"),("release_equivalence","Cross-version equivalent Recalculation")) if k in v]
        refs.extend(link(study["review"],study["name"]) for study in ledger.get("remediation",[]) if key in study["nodes"])
        if v.get("accepted_history"):
            prior=historical[key]
            require(v["accepted_history"]["receipt"]==prior["receipt"], "Historical workbench receipt mismatch")
            refs.extend(link(prior[k],caption) for k,caption in (("subject","Historical Object"),("review","Historical review")) if k in prior)
        if v.get("measurements"):
            summary = []
            for measurement in v["measurements"]:
                times = [datetime.fromisoformat(t).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                         for t in measurement["window"]]
                summary.append(link(measurement["review"],measurement["status"]+"· test subject build"+measurement["candidate"]["sha256"][:12]
                                    +" · "+" to ".join(times)+" UTC"))
            refs.append("<details><summary>Run in turn("+str(len(summary))+")</summary>"+"<br>".join(summary)+"</details>")
        if v["state"]=="WAIT_DEPENDENCIES":
            decision=v.get("decision_by_build",{}).get(ledger["reference_candidate"]["sha256"])
            if decision:
                refs.insert(0,link(decision["review"],"Independent recalculations for this edition"+decision["status"]))
        items.append("<tr><td>"+escape(key)+"</td><td>"+escape(STATES[v["state"]])+"</td><td>"+
                     escape(",".join(v["waiting_on"]))+"</td><td>"+" · ".join(refs)+"</td></tr>")
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>EAIEF Isolate the receipt desk account</title><style>body{font:16px system-ui;color:#182934;max-width:85rem;margin:2rem auto;padding:0 1rem}'
            'table{border-collapse:collapse;width:100%}td,th{padding:.45rem;border-bottom:1px solid #bccbd2;text-align:left;overflow-wrap:anywhere}'
            'input{font:inherit;padding:.5rem;margin:.8rem 0}a{color:#135875}</style><h1>EAIEF Isolate the receipt desk account</h1>'
            '<p>CR-F2-005 · System Autorecord Version, Actual Window and Results.F5 Do it again by specific site.</p><p>'+
            link(pointer["ledger"],"all nodes and evidence")+" · "+link(pointer["tasks"],"160 task cards")+" · "+
            link(ref(BASE/"Development and Acceptance Revision.md"),"Baseline revision")+" · "+link(ref(RUN/"execution-and-outstanding-gates.md"),"Execution Status and Outstanding Gates")+" · "+
            link(ref(QUEUE/"unaccepted-assessments.json"),"Failure to adopt a review record")+
            '</p><p>'+link(ledger["reference_candidate"],"Current Verify Build")+" SHA-256 "+ledger["reference_candidate"]["sha256"][:16]+
            '…</p>'+''.join('<p>'+link(s["review"],s["name"])+" · "+escape(s["window"][0])+" to "+escape(s["window"][1])+'</p>' for s in ledger.get("comparisons",[]))+
            ('<details><summary>Fix, return to the original and recalculate the new blind questions('+str(len(ledger["remediation"]))+')</summary><ul>'+
             ''.join('<li>'+link(s["review"],s["name"])+' · '+escape(",".join(s["nodes"]))+'</li>' for s in ledger["remediation"])+'</ul></details>'
             if ledger.get("remediation") else '')+
            ''.join('<p>'+link(item["review"],item["release"]+"Installation review failed")+" · "+escape(item["windows"][0][0])+" to "+escape(item["windows"][-1][1])+'</p>'
                            for item in ledger["rejected_installations"])+
            '<label>Find Node or Status <input id="query" type="search"></label><table><thead><tr><th>Node</th><th>Status</th>'
            '<th>Missing direct dependencies</th><th>Evidence</th></tr></thead><tbody>'+"".join(items)+
            '</tbody></table><script>document.querySelector("input").oninput=e=>{for(const r of document.querySelectorAll("tbody tr"))'
            'r.hidden=!r.textContent.toLowerCase().includes(e.target.value.toLowerCase())}</script></html>')


def publish(current):
    raw = encoded(current)
    ledger = frozen_file(QUEUE/("ledger-"+old.sha256(raw).hexdigest()+".json"),raw)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf,delimiter="\t",lineterminator="\n")
    writer.writerow(["Task card","Name","Status","Missing direct dependencies","Receipt"])
    for c in decode((BASE/"tasks/session_cards.json").read_bytes())["tasks"]:
        r = current["nodes"][c["id"]]
        writer.writerow([c["id"],c["title"],r["state"],",".join(r["waiting_on"]),r.get("receipt","")])
    body = buf.getvalue().encode("utf-8")
    table = frozen_file(QUEUE/("tasks-"+old.sha256(body).hexdigest()+".tsv"),body)
    atomic(QUEUE/"current.json",encoded(dict(revision=REVISION,ledger=ledger,tasks=table)))
    def md_link(obj, label):
        path = Path(os.path.relpath(ROOT/obj["path"],RUN)).as_posix()
        return "["+label+"](<"+path+">)"
    lines = ["# EAIEF implemented and residual acceptance standards","",
             "CR-F2-005 uses publicly available data that are synthesized or licensed. The system is based on real running records Build, window, judgement and independent recalculation.",
             "Current build to be verified"+md_link(current["reference_candidate"],"Install package")+",SHA-256 is `"+current["reference_candidate"]["sha256"]+"`.",
             f"Included in this account book {len(current['nodes'])} Nodes.{len(current['ready'])} Item is eligible for first dispatch,{len(current['measured_open'])} Relianced, to be measured or amended, item by item manual approval team 0."+
             md_link(ledger,"Nodal evidence")+" · "+md_link(table,"160 task cards"),"",
             "160 Standing by a taskcard,"+",".join(f"{STATES[s]} {v} Chang!" for s,v in current["card_counts"].items())+".","",
             ]
    if current["f4_open_dependencies"]:
        snapshot=next((s["review"] for version in ("040","037") for s in current["remediation"]
                       if s["review"]["path"].endswith(f"/remediation-{version}/review/open-node-inventory.json")),None)
        evidence=read(snapshot)["nodes"] if snapshot else {}
        columns="| Node | Reliance Path | Current status |"
        lines+=["# F4 's Unsolved Dependence","","The following table shows the shortest path of dependence from the F4 to the unsolved technical nodes.","",
                columns+(" Evidence to be completed |" if evidence else ""),"|---|---|---|"+("---|" if evidence else "")]
        for key,row in sorted(current["f4_open_dependencies"].items()):
            status=STATES[row["state"]]
            if row["review"]:status=md_link(row["review"],status)
            line=f"| {key} | {' → '.join(row['path'])} | {status} |"
            lines+=[line+(" "+evidence[key]["remaining"]+" |" if key in evidence else "")]
        lines+=[""]
        if snapshot:lines+=[md_link(snapshot,"The subjects of the eight nodes, the originals and the itemized evidence.")+".",""]
    current_matrix=RUN/"review/matrix-pair-024.json"
    if current.get("remediation"):
        lines += ["# fixes and returns", "",
                  "Recalculate the following according to the actual version and scope of each trial. Build promotions are still based on the full acceptance standard.",""]
        studies = {s["review"]["path"]:s["review"] for s in current["remediation"]}
        def finding(relative):
            path = (RUN/relative).relative_to(ROOT).as_posix()
            return read(studies[path]) if path in studies else None
        per_source=finding("remediation-037/source-row-diagnosis/business-source-coverage.json")
        if per_source:
            lines+=["# Retrieving the subject-by-issue review of the change","",
                    "035 There’s a fixed budget 3 A pair of keys is made right or wrong, free budget has 5 items.T05 Number of receipt with a free transfer authorization, model still selects a transfer."
                    "AC06 and AC14 Last line of operations under a fixed budget JSON They’re all cut off."
                    +md_link(ref(RUN/"remediation-037/source-row-diagnosis/business-source-coverage.json"),"Original text, options and evidence boundary for 8 missing points")+".",""]
        series=finding("remediation-037/source-row-diagnosis/review.json")
        if series:
            lines+=[f"in {series['calls']} Under control replay, the following table records the actual selection of each missing key. Retain source properties and paragraph structure of the whole text while emptying the text.","",
                    "| use case | Budget | Seeds | Without retrieval → Full text | Empty Text | Lines that can be restored after removal alone | The whole group of deleted recoverable sources |",
                    "|---|---|---:|---|---|---|---|"]
            for row in series["keys"]:
                label="Fixed" if row["mode"]=="fixed" else "Free"
                singles=",".join(row["individual_removals_that_repair"]) or "None"
                groups=",".join(g["label"] for g in row["groups"] if g["removal_repairs"]) or "None"
                lines+=[f"| {row['task']} | {label} | {row['seed']} | {row['baseline']} → {row['original_full']} | "
                        f"{row['empty_with_full_attributes']} | {singles} | {groups} |"]
            lines+=["",md_link(ref(RUN/"remediation-037/source-row-diagnosis/review.json"),"Receipt for each original, separate and deleted line")+".",""]
        development=finding("remediation-037/source-locator/review.json")
        if development:
            s=development["developer_scores"]
            lines+=[f"037 After separate rows of source identification, the identity is read from {s['locator']['ordinary']}/48 Down to {s['locator']['locator']}/48."
                    "Development filter not passed,037 Retain it for diagnostic re-examination."
                    +md_link(ref(RUN/"remediation-037/source-locator/review.json"),"Development of a comparison between original and original")+".",""]
        for track,label in (("rendering","037 and original weights"),("model-capability","035 and 7B weights for separate records")):
            relative="remediation-037/"+track+"/review/disposition.json"
            scored=finding(relative)
            if not scored:continue
            lines+=["#### "+label,"","| Budget | Full title / Without retrieval | Original Queue to Lower Boundaries | New blind question complete / Without retrieval | The blind match the lower bounds |",
                    "|---|---:|---:|---:|---:|"]
            for mode,title in (("fixed","Fixed"),("free","Free")):
                v=scored["regimes"][mode]
                lines+=[f"| {title} | {v['original']['D_full']}/72 · {v['original']['baseline']}/72 | {100*v['original_ci'][0]:.2f} percentage points | "
                        f"{v['blind']['D_full']}/72 · {v['blind']['baseline']}/72 | {100*v['blind_ci'][0]:.2f} percentage points |"]
            lines+=["",md_link(ref(RUN/relative),"Key-by-key recalculation decision on promotion with the object")+".",""]
            if track=="model-capability":
                panel=read(scored["links"]["blind"]);parts=[]
                for m,title in (("fixed","Fixed"),("free","Free")):
                    cohort=[r for r in panel["items"] if r["mode"]==m and r["arm"]=="D_full" and r["condition"]=="insufficient"]
                    parts.append(f"{title}Budget {sum(r['actual']==r['target'] for r in cohort)}/{len(cohort)}")
                lines+=["The correct number of complete projects in the current object's new blind test questions that need to be filled with recognition value is"+",".join(parts)+"."
                        +md_link(scored["links"]["blind"],"Six business scenes, originals, observations and seals to save the answers.")+".",""]
        attribution=finding("remediation-037/model-capability/attribution/independent-review.json")
        if attribution:
            lines+=[f"035/7B of {attribution['native_calls']} Sub-group: Replay achieves the same results under two budgets.T03 Add dbt After a successful operation, the model abandoned the pre-deployment impact assessment."
                    "T-AC-03 Wrong answer if only the complete search format is written with or without records is deleted and none of the business lines has been restored."
                    "T01 The correct revision depends on the monthly detail,T06 The correct revision depends on the withdrawal record."
                    +md_link(ref(RUN/"remediation-037/model-capability/attribution/independent-review.json"),"Interventions and real responses")+".",""]
        layout=finding("remediation-040/layout/development-selection.json")
        if layout:
            lines+=["Do it again 80 After the control replay, the information, then the problem, is recovered under both budgets T03, And keep it safe T01 and T06 The correct revision."
                    "T-AC-03 Wrong answer still in eight body, sequence and description combinations under full source properties. The system will then 036 and 7B Grouping separate logs, filtering for new developments."
                    +md_link(ref(RUN/"remediation-040/layout/review.json"),"Full combination of four categories of lost and lost.")+
                    " · "+md_link(ref(RUN/"remediation-040/layout/development-selection.json"),"Sieve results of single-factor changes")+".",""]
        joint_order=finding("remediation-040/order-capability/review/joint-disposition.json")
        if joint_order:
            lines+=["###036 with the 7B weight of a separate record","","Each grid has 72 observations, recalculated by pre-recorded task or theme group.","",
                    "| Theme | Budget | Full programme | Without retrieval | Bottom boundary of pairing | It’s right by mistake | From right to wrong |","|---|---|---:|---:|---:|---:|---:|"]
            labels={"original":"Freeze original question","identity":"New blind question of the same sex of objects","clearance":"License to deal with the blinding question"}
            for m,title in (("fixed","Fixed"),("free","Free")):
                for name,value in joint_order["regimes"][m].items():
                    lower=value["ci95_num_over_72"][0]/72*100
                    lines+=[f"| {labels[name]} | {title} | {value['full']} | {value['baseline']} | {lower:.2f} percentage points | {value['benefited']} | {value['harmed']} |"]
            decision="Meet the two-arm qualification criteria" if joint_order["formal_two_arm_pass"] else "Not promoted"
            lines+=["",f"The object{decision}."+md_link(ref(RUN/"remediation-040/order-capability/review/joint-disposition.json"),"Independent denominator, original key-by-key review and disposal")+".",""]
            id_receipt=finding("remediation-040/identity-transfer/review/identity-adapter-receipt.json")
            if id_receipt:
                batch=read(id_receipt["result"]);cohorts=[]
                for mode,title in (("fixed","Fixed"),("free","Free")):
                    group=batch["regimes"][mode]["by_state"]["other_pair"]
                    cohorts.append(f"{title}Budget {group['baseline']}/{group['n']} → {group['full']}/{group['n']}")
                lines+=["When the final record only proves the relationship between another object, the correct number after the search is:"+",".join(cohorts)+"."
                        +md_link(id_receipt["result"],"The four groups of the same object, the different object, the other object and the missing person")+".",""]
        factor=finding("remediation-040/identity-factor/independent-review.json")
        if factor:
            values=[]
            for mode,title in (("fixed","Fixed"),("free","Free")):
                cells=factor["modes"][mode]["cells"]
                correct=[cells[k].get("U",0) for k in ("neither","prototype_only","foreign_final_only","both")]
                values.append(title+"Budget"+",".join(f"{v}/18" for v in correct))
            lines+=["Replace the two directional judgements with neutral formulations on the same set of topics, retaining the President, objects, questions and options."
                    "The number of errors correctly identified in the order in which both articles are neutral, only drafts, only one final review and both are judged are:"
                    +";".join(values)+"."+md_link(ref(RUN/"remediation-040/identity-factor/independent-review.json"),"108 new reasoning and 36 original anchor-by-key recalculations")+".",""]
        upstream=finding("remediation-041/row-index/upstream-review.json")
        if upstream:
            observed=upstream["qdrant_selection"]
            lines+=[f"in {observed['documents']} Multiple hits on composites, separate matching fields {observed['flat_false_positives']} Grandpa."
                    f"Embedded filters are clear {observed['nested_parents']} Information, but return the whole file is still loaded {observed['nested_payload_extra_lines']} Okay,"
                    f"It’s just the record back {observed['matching_atomic_lines']} records."
                    +md_link(ref(RUN/"remediation-041/row-index/upstream-review.json"),"Qdrant Fixed Source, Graphiti Time Evidence and isolated Recalculation")+".",""]
        line_trial=finding("remediation-041/row-index/joint-review.json")
        if line_trial:
            lines+=["###041 Line-by-line indexing","","| Theme | Budget | Add Search | Without retrieval | Match 95% Bottom |",
                    "|---|---|---:|---:|---:|"]
            for key,label in (("original","Freeze original question"),("identity","Previously on I.D. Misidentification"),("fresh_041","The new blind question in the six trades")):
                for mode,title in (("fixed","Fixed"),("free","Free")):
                    row=line_trial["panels"][mode][key]
                    lines+=[f"| {label} | {title} | {row['full']}/72 | {row['baseline']}/72 | {row['lower_count']*100/72:.2f} percentage points |"]
            lines+=["",md_link(ref(RUN/"remediation-041/row-index/joint-review.json"),"Key-by-key pairing, return of old questions and sealing of new volumes, record keeping")+".",""]
        deliver_trial=finding("remediation-042/post-generation/identity-replay/001/independent-review.json")
        if deliver_trial:
            lines+=["##042 Pre-delivery evidence verification","","| 041 Old Identity | That’s the correct answer | Correct delivery | Final and successful delivery | The correct answer was blocked | Discrepancies are cleared |",
                    "|---|---:|---:|---:|---:|---:|"]
            identity=deliver_trial["statistics"]["041"]
            for mode,title in (("fixed","Fixed budget"),("free","Free budget")):
                cells=[g for g in identity["cells"] if g["mode"]==mode and g["arm"]=="D_full"]
                paired=identity["paired"][mode]
                positive=[g for g in cells if g["valid_positive"]]
                foreign=next(g for g in cells if g["state"]=="other_pair")
                lines+=[f"| {title} | {paired['raw']['full']}/72 | {paired['delivered']['full']}/72 | "
                        f"{sum(g['verified'] for g in positive)}/{sum(g['valid_positive'] for g in positive)} | "
                        f"{sum(g['valid_correct_raw_withheld'] for g in positive)} | {foreign['unsupported_substantive_delivered']}/{foreign['n']} |"]
            lines+=["",md_link(ref(RUN/"remediation-042/post-generation/identity-replay/001/independent-review.json"),"Original model answer, caller receipt, final review source line and withdrawal")+".",""]
        lifecycle=finding("remediation-043/claim-lifecycle/independent/review.json")
        if lifecycle:
            lines+=[f"On the same date as on the determination that it has been withdrawn,042 Overdue answers delivered. The old bag passed {lifecycle['passed']['042']}/{lifecycle['n_per_package']},"
                    f"043 Pass {lifecycle['passed']['043']}/{lifecycle['n_per_package']}. This group of examples covers the original determination, the different object, the time of validity of the withdrawal and the time of notice."
                    +md_link(ref(RUN/"remediation-043/claim-lifecycle/independent/review.json"),"Individual differences between the two pilot packages at the point of departure")+".",""]
        for version,path in (("042","remediation-042/post-generation-transfer/receipt-contract-review.json"),
                             ("043","remediation-043/claim-lifecycle/transfer-replay-001/receipt-contract-review.json")):
            fresh_delivery=finding(path)
            if not fresh_delivery:
                continue
            lines+=[f"### {version} The six-sector blind question for delivery","","| Budget | Retrieval group | That’s the correct answer | Correct delivery | There’s a final and delivery right | The correct answer was blocked | Unfounded assertion of release |",
                    "|---|---|---:|---:|---:|---:|---:|"]
            for mode,title in (("fixed","Fixed"),("free","Free")):
                for arm,name in (("D_full","Complete"),("baseline","Without retrieval")):
                    item=fresh_delivery["groups"][mode+"/"+arm+"/overall"]
                    lines+=[f"| {title} | {name} | {item['raw_correct']}/{item['n']} | {item['caller_correct']}/{item['n']} | "
                            f"{item['positive_evidenced']}/{item['positive']} | {item['false_refusal']} | {item['unsupported_assertion']} |"]
            lines+=["",f"This group delivers verification of new real model calls {fresh_delivery['new_model_generations']} times."
                    +md_link(ref(RUN/path),"Native receipt, collection, source and two-bed pairing")+".",""]
        weight=finding("remediation-041/weight-comparison/native-review.json")
        ordinary14=finding("remediation-040/model-14b/original/review.json")
        if ordinary14:
            residuals={m:{(r["task"],r["seed"],r["arm"]) for r in v["rows"] if not r["correct"]}
                       for m,v in ordinary14["regimes"].items()}
            if all(keys=={("T02",43,"D_full"),("T02",43,"baseline")} for keys in residuals.values()):
                lines+=["14B I’ve only got two budgets left T02 I don’t think so 43 The common error of seed number one. The original search data gave the production time molecules and denominators of the current rules;"
                        "The correct option also refers to differences in the old statements, whereas the original search text did not provide this historical rule. Both groups are wrong. They can’t classify this as retrogressive."
                        +md_link(ref(RUN/"remediation-040/model-14b/original/review.json"),"14B Question-by-Question Answer")
                        +" · "+md_link(ref(RUN/"remediation-031/diagnosis/source-coverage.json"),"Query old question sources overwrite")+".",""]
        if weight:
            lines+=["##036 with 14B weight independent test","","| Theme | Budget | Add Search | Without retrieval | Match 95% Bottom |",
                    "|---|---|---:|---:|---:|"]
            for key,label in (("original","Freeze original question"),("fresh","This pre-enclosed new blind question")):
                for mode,title in (("fixed","Fixed"),("free","Free")):
                    row=weight["panels"][mode][key]
                    lines+=[f"| {label} | {title} | {row['full']}/72 | {row['baseline']}/72 | {row['lower_count']*100/72:.2f} percentage points |"]
            lines+=["",md_link(ref(RUN/"remediation-041/weight-comparison/native-review.json"),"Both groups use 14B as original receipt and independently recalculated")+".",""]
        host_audit=finding("remediation-041/cross-host-handoff/audited-review.json")
        if host_audit:
            host=read(host_audit["assessment"])
            lines+=[f"Two Claude Code Process requests for the same handover and receiving library retention {host['receiver_rows']} Article, then by Codex to read check points and operational status of the recipient."
                    +md_link(ref(RUN/"remediation-041/cross-host-handoff/independent-review.json"),"Local host, independent process and receiver")+".",""]
        dfs=finding("remediation-042/onelake-protocol/002/independent-review.json")
        if dfs:
            lines+=[f"Local Fabric and Entra Simulator uses a standalone process. I’ve been through this DFS protocol written {dfs['physical_files']} Product Generation File,"
                    f"Independent readback after restarting and recertifying {dfs['delta_versions']} items Delta Version,{dfs['distinct_changed_watermarks']} Changermark and "
                    f"{dfs['restores']} ♪ And then roll back ♪,{dfs['matched_key_values']} The difference between a key value is zero. Named Fabric,Warehouse and SSRS Qualifications for service are still pending."
                    +md_link(ref(RUN/"remediation-042/onelake-protocol/002/independent-review.json"),"Original HTTP results and files Recalculation")+".",""]
        file_trace=finding("remediation-041/legacy-file-trace/independent-review.json")
        if file_trace:
            by_file=[s["operations"][op] for s in file_trace["stages"] for op in ("read","preview")]
            lines+=[f"024 One old version reading and preview before and after backup recovery,Windows File event recorded in database reading request {sum(s['database_read'] for s in by_file)} times,"
                    f"Database writing request {sum(s.get('database_write',0) for s in by_file)} times."
                    +md_link(ref(RUN/"remediation-041/legacy-file-trace/independent-review.json"),"I/O verified by process, specific file and call window")+".",""]
        serial=finding("remediation-040/serialized-source/review.json")
        if serial:
            lines+=["Expand single rows while maintaining the same information, order of questions and instructions JSON of 32 Every pair gives the same answer."
                    "Keeps original locator and replaces it with a neutral locator 32 Yeah, it’s the same.T-AC-03 All in two 16 Wrong answer in group."
                    +md_link(ref(RUN/"remediation-040/serialized-source/review.json"),"Cross-intervention, real source and key-by-key")+".",""]
        empty_pairs=finding("remediation-040/serialized-source/empty-locator-pairs.json")
        if empty_pairs:
            lines+=["Another group of T-AC-03s retains the same sentence without search of the body of the text and full reasoning parameters. The conversion of the non-retrieving source identifier to a full programme identifier or a neutral logo only makes A a C under both budgets."
                    +md_link(ref(RUN/"remediation-040/serialized-source/empty-locator-pairs.json"),"Byte difference and 16 Primary observations")+".",""]
        locators=finding("remediation-040/serialized-source/original-locator-inventory.json")
        if locators:
            lines+=["All 288 original entrys for 035/7B include the title and variant name in the source identifier. The original two-arm score reflects the difference between the two complete entries, and the impact of the business information body is determined by combining the single factor."
                    +md_link(ref(RUN/"remediation-040/serialized-source/original-locator-inventory.json"),"Scope and source fields actually sent")+".",""]
        fresh_serial=finding("remediation-040/serialized-source/development/review.json")
        if fresh_serial:
            counts=[]
            for m,title in (("fixed","Fixed"),("free","Free")):
                score=fresh_serial["regimes"][m]["totals"]
                counts.append(f"{title}Budget, single line JSON {score['source_json']}/72, Expand in the same order {score['rows_first_plain']}/72, Original 035 {score['original_035']}/72")
            verdict="Meet candidate development screening conditions" if fresh_serial["eligible_for_candidate_consideration"] else "Not meeting candidate development screening criteria"
            lines+=["The independent development of four new industries covers the same, different, missing, withdrawn and source identification."+".".join(counts)+f". Single line JSON {verdict}."
                    +md_link(ref(RUN/"remediation-040/serialized-source/development/review.json"),"New industry four-arm-by-key results and counterfactual contrasts")+".",""]
        boundary=finding("remediation-038/record-boundary/review.json")
        if boundary:
            lines+=[f"038 in {boundary['calls']} Unmarked and incomplete records in sub-development judgement. Both of the performances are shown as: 40/96, Source Identity Read From 16/24 Down to 15/24, Failure to meet pre-registration development standards."
                    +md_link(ref(RUN/"remediation-038/record-boundary/review.json"),"038 Development Filter")+".",""]
        scope_review=finding("remediation-039/evidence-scope/review.json")
        if scope_review:
            scores=scope_review["scores"]
            totals={a:sum(r[a] for k,r in scores.items() if k.startswith("transfer/")) for a in ("ordinary","scoped")}
            outcome="Development screening conditions have been fulfilled" if scope_review["eligible"] else "Development filter not fulfilled"
            lines+=[f"039 in 7B Request item by item to verify operations, objects and versions.36 The correct number of conversions from {totals['ordinary']} And become {totals['scoped']},{outcome}."
                    +md_link(ref(RUN/"remediation-039/evidence-scope/review.json"),"039 Cross-checking of operational status, source identity and counter-fact")+".",""]
        discriminator=finding("remediation-040/context-metadata/independent-review.json")
        if discriminator:
            lines+=[f"From 035 The normal authorized entrance has been rebuilt {discriminator['original_prompt_byte_matches']} Quote Input. In both sets of new business information, the four types of support, opposition, different objects and missing documents can be distinguished from the text."
                    "The same access rights and source identity are readable only and cannot be inferred from the business relationship."
                    +md_link(ref(RUN/"remediation-040/context-metadata/independent-review.json"),"Field-by-field comparison of package structure with text")+".",""]
        catalog=finding("remediation-040/identity-catalog-binding/independent-review.json")
        if catalog:
            totals=catalog["original_blind_totals"]
            lines+=[f"I’m blind {totals['n']} In each request, the relationship operation authorization is {totals['native_relation_grants']} items."
                    "Also use authorized from the product M03 When relationships go through, two verified sources can map the same normative identity, and the ambiguity conflicts with unverified mappings."
                    +md_link(ref(RUN/"remediation-040/identity-catalog-binding/independent-review.json"),"17 Actual Sources and Map Records, Input Permissions and Operation Results")+".",""]
        propagation=finding("remediation-037/node-work/buildbot/run/002/propagation-dbt-review.json")
        if propagation:
            d=propagation["distributions"]
            lines+=[f"Hosted CI of {len(propagation['invocations'])} Isolation dbt Run through {propagation['dbt_tests_passed']} Data testing."
                    f"Physical copy differential confirmed late for addition {propagation['late_changes']['inserted']} Item, deletion {propagation['late_changes']['deleted']} items."
                    f"Locally Submitted to Queries P95 is {d['commit_to_queryable_ms']['p95_ms']:.3f} ms, Release to Independent Readback As {d['publish_to_readback_ms']['p95_ms']:.3f} ms."
                    +md_link(ref(RUN/"remediation-037/node-work/buildbot/run/002/propagation-dbt-review.json"),"Observation of the operation, differential and dissemination of the same watermark")+".",""]
        policy=finding("remediation-039/policy-read-024/independent-review.json")
        if policy:
            timing=policy["independently_recomputed"]
            lines+=[f"024 of {policy['successful_authorized_reads']} Locally read bindings {policy['keys']} Original Key,"
                    f"Strategy segment for fixed and free budgets P95 Both {timing['fixed']['nonoverlapping_components']['p95_ms']:.4f} and "
                    f"{timing['free']['nonoverlapping_components']['p95_ms']:.4f} ms, Both below 50 ms Upper limit."
                    +md_link(ref(RUN/"remediation-039/policy-read-024/independent-review.json"),"Policy function, full reading and withdrawal independent timer")+".",""]
        os_reads=finding("remediation-040/legacy-os-audit/independent-review.json")
        if os_reads:
            lines+=["The legal old package 024 is read and previewed in each of the two new processes. Windows records zero entries for each of the four calls."
                    +md_link(ref(RUN/"remediation-040/legacy-os-audit/independent-review.json"),"System I/O Count and Loaded Modules")+".",""]
        latest=current.get("retrieval_qualification")
        if latest:
            version=Path(latest["candidate"]["path"]).parent.parent.name[-3:]
            lower=latest["lower_by_budget"]
            decision="Two sets of originals, not bad. The threshold is met." if latest["original_criterion_met"] else "Overall non-wrongness Not passed, retention of research candidate status"
            lines += [f"Recalculates the most recent construction by product weight as {version},{decision}. Fixed Budget Bottom {100*lower['fixed']:.2f} percentage points,"
                      f"Under the Free Budget {100*lower['free']:.2f} Percentage point, original threshold −5.00 percentage points."
                      +md_link(latest["review"],"Question-by-Queue Result")+".",""]
        order_result=finding("remediation-036/review/outcome.json")
        if order_result:
            lines += ["## # 036 Questions and information sequence test","",
                      "| Budget | Full title / Without retrieval | Match Lower Boundaries | It’s fixed 030 Original Lost Key | New blind question complete / Without retrieval | The blind match the lower bounds |",
                      "|---|---:|---:|---:|---:|---:|"]
            for mode,title in (("fixed","Fixed"),("free","Free")):
                r=order_result["regimes"][mode]
                scores=r["scores"];blind=r["blind_scores"]
                lines += [f"| {title} | {scores['D_full']}/72 · {scores['baseline']}/72 | {100*r['ci95'][0]:.2f} percentage points | "
                          f"{len(r['original_030_harms_repaired'])}/3 | {blind['D_full']['frozen_correct']}/36 · {blind['baseline']['frozen_correct']}/36 | "
                          f"{100*r['blind']['ci95'][0]:.2f} percentage points |"]
            lines += ["",md_link(order_result["links"]["original"],"Key-by-Key Reply")+" · "
                      +md_link(order_result["links"]["blind"],"independent of three types of new business scenarios")+".",""]
        rollback=finding("remediation-036/review/workspace-rollback.json")
        if rollback:
            lines += ["036 Retains as research construction. The default development workspace has recovered 035 information presentation and both development and historical review portals have been physically validated from the new process."
                      +md_link(studies[(RUN/"remediation-036/review/workspace-rollback.json").relative_to(ROOT).as_posix()],"Back and double-view check")+".",""]
        merged=finding("remediation-033/review/outcome.json")
        if merged:
            for mode,label in (("fixed","Fixed"),("free","Free")):
                row=merged["regimes"][mode]
                full,base=(row["new_blind"]["033/"+arm] for arm in ("D_full","baseline"))
                lo,hi=row["blind_contrast"]["ci95"]
                lines += [f"033 {label}The budget ’ s new full-blown programme {full['frozen_correct']}/{full['n']},"
                          f"No search contrast {base['frozen_correct']}/{base['n']}, Situational pairing [{lo*100:.2f}, {hi*100:.2f}] percentage points.",""]
        current_merge=finding("remediation-034/review/outcome.json")
        if current_merge:
            lines += ["##034 Retrospect of installation packages",""]
            for mode,label in (("fixed","Fixed budget"),("free","Free budget")):
                row=current_merge["regimes"][mode]
                counts=row["paired"]
                blind=row["blind_scores"]
                lo,hi=row["blind_contrast"]["ci95"]
                lines += [f"{label}In the original title, the searcher {counts['gained']} Turn one key from the wrong,{counts['lost']} Turn a key from the right."
                          f"030 Three keys to the budget to lose points have been repaired {len(row['repaired_030_harms'])} items."
                          f"New Full Blindness Program {blind['D_full']['frozen_correct']}/36, Without retrieval {blind['baseline']['frozen_correct']}/36,"
                          f"Matching Differences 95% Interval [{lo*100:.2f}, {hi*100:.2f}] percentage points.",""]
            lines += [md_link(current_merge["inputs"]["blind"],"New blind test questions, words and actual sending records")+" · "
                      +md_link(current_merge["inputs"]["installation"],"Cold installation and host verification")+".",""]
        installer=finding("remediation-035/review/installation.json")
        if installer:
            lines += ["034 Found reference host’s record when mode cold starts.035 Record a replacement relationship and keep a copy of the old host,"
                      "The list of two groups of members was validated after the cold installation and both modes were completed for initial start-up, reconnection and shutdown of browsers."
                      +md_link(studies[(RUN/"remediation-035/review/installation.json").relative_to(ROOT).as_posix()],"035 Actual installation records")+".",""]
        envelope=finding("remediation-033/envelope-diagnosis/review.json")
        if envelope:
            lines += [f"033 Yes {envelope['discordant_keys']} A combination of budgets, tasks and seeds scored differently in both arms, completed {envelope['native_calls']} Replayed under Control."
                      "Under the Free Budget,AC-06 The text is not answered correctly in all four appearances.AC-18 When the two missing points are added to the text, the information is answered correctly and the questions are answered wrongly."
                      "AC-14 and T05 We’ll get the information back in time."
                      +md_link(studies[(RUN/"remediation-033/envelope-diagnosis/review.json").relative_to(ROOT).as_posix()],"Ten conditions and a letter")+".",""]
        literal=finding("remediation-033/literal-030/review/overall-gate.json")
        if literal:
            lines += ["030 It’s the original 144 A genuine search has a byte difference between the original view and the rendering string,144 No retrieving agreement."
                      "After correcting the word meta-tool’s processing of the word transfer, the independent application press GGUF The vocabulary is countered and aligned to each other 288 The letter."
                      "Three original missing points are still wrong in the two-tier budget.",""]
        alternate=current.get("alternative_model_qualification")
        if alternate:
            experiment=read(alternate["review"])
            lines += ["###033 Independent model object comparison","","| 1.5B Two arms | Full programme | Without retrieval | Matching Differences 95% Interval(Percentage Point) |","|---|---:|---:|---:|"]
            for mode,label in (("fixed","Fixed budget"),("free","Free budget")):
                group=experiment["regimes"][mode];lo,hi=group["paired_ci95"]
                lines += [f"| {label} | {group['arm_scores']['D_full']}/72 | {group['arm_scores']['baseline']}/72 | [{100*lo:.2f}, {100*hi:.2f}] |"]
            lines += ["",md_link(alternate["review"],"1.5B Weights, implementation costs and key-by-key original")+".",""]
            heldout=finding("remediation-033/model-1p5/review/blind-fresh.json")
            if heldout:
                for mode,label in (("fixed","Fixed"),("free","Free")):
                    scores=heldout["scores"][mode]
                    full,base=(scores["033/"+arm] for arm in ("D_full","baseline"))
                    lo,hi=heldout["comparisons"][mode]["contrasts"]["033_retrieval"]["ci95"]
                    lines += [f"1.5B {label}A complete budget programme for new blinds {full['frozen_correct']}/{full['n']},"
                              f"Control {base['frozen_correct']}/{base['n']}, Situational pairing [{100*lo:.2f}, {100*hi:.2f}] percentage points.",""]
        causes=finding("remediation-025/review/cause-mapping.json")
        if causes:
            c=causes["cause_counts"]
            lines += [f"024 of 557 Business failure in progress,{c['model_disagrees_with_native_facts']} Discrepancies between conclusions and source facts,"
                      f"{c['model_selects_incompatible_guarded_route']} Division chooses a route that does not meet the control conditions,"
                      f"{c['model_selects_incomplete_workflow']} Missing Business Action or Readback,{c['policy_no_retrieved_basis']} Missing Policy Reference.",""]
        business=read(current["business_remediation_basis"]) if current["business_remediation_basis"] else None
        if business:
            t=business["transitions"]
            lines += [f"025 of {business['verified_business']} It’s a primary survey,{business['met']} Achieved,"
                      f"{business['failed']} Item not met. The failed key was {t['gained']} Item converted to target,"
                      f"The original key to the target is {t['lost']} Degradation. There’s something else {business['unmeasured']} A specific key is missing original evidence and kept in the total denominator.",""]
            if "correction" in business:
                first=read(business["original"])
                lines += [f"AC-18 The review scores two complete replays and batches with missing items, leaving empty values."
                          f"It’s revised {business['changed']} One key. First count {first['met']} The record of compliance is still retroactive."+
                          md_link(business["correction"],"Native model and rating ledger recalculation")+".",""]
            by_cause=business["by_original_cause"]
            lines += ["| 024 Original failure reason | 025 Change to Achieving | 025 Still failed |","|---|---:|---:|"]
            for key,label in (("model_disagrees_with_native_facts","The conclusions are not consistent with the source facts"),
                              ("model_selects_incompatible_guarded_route","Operation or rating does not meet control requirements"),
                              ("model_selects_incomplete_workflow","Business Action Missing or Read Back"),
                              ("policy_no_retrieved_basis","Unquoted policy rationale")):
                totals=by_cause[key]
                lines.append(f"| {label} | {totals.get('gained',0)} | {totals['both_failed']} |")
            priority=current["business_remediation_priority"]
            lines += ["","Press 025 to sort the number of unachieved keys, the first six being" +
                      ",".join(f"{x['task']}({x['failed']} items)" for x in priority[:6]) +
                      ". See item by item basis"+md_link(business["keys"],"Original business results and two editions of conversion detail")+".",""]
        for mode,title in (("fixed","Fixed"),("free","Free")):
            observed=finding("remediation-025/review/original-"+mode+"-recalculation.json")
            if observed:
                metrics=observed["full_vs_baseline"]["025"]
                noninferior="reached" if metrics["noninferior"] else "not reached"
                lines += [f"{title}Selection of the budget as its original title {observed['totals']['024']}/1008 And become {observed['totals']['025']}/1008."
                          f"025 Full programme paired with no search baseline {metrics['full_correct']}/72,{metrics['baseline_correct']}/72,"
                          f"{noninferior}Non-defunct criteria for pre-recording.",""]
        blind=finding("remediation-025/review/blind-recalculation.json")
        if blind:
            lines += [f"36 In the new blind question,,024 correct {blind['totals']['024']} Dow,025 correct {blind['totals']['025']} Dow."
                      f"Matching Differences 95% interval of [{100*blind['paired_ci95'][0]:.2f}, {100*blind['paired_ci95'][1]:.2f}] percentage points.",""]
        rates=finding("remediation-026/review/blind-recalculation.json")
        if rates:
            f=rates["facts"]
            lines += [f"026 Independent recalculation {f['verified_correct']}/{f['positive']} Six values and sources of complete group tables,"
                      f"{f['unresolved_correct']}/{f['negative']} Retention of incomplete or inconsistent group of materials not yet resolved."
                      f"The model in this set of blind questions is selected as 025 correct {rates['native_totals']['025']}/36,026 correct {rates['native_totals']['026']}/36.",""]
        sources=finding("remediation-028/review/blind-recalculation.json")
        installation=finding("remediation-028/review/installation.json")
        if sources and installation:
            counts=sources["counts"]
            require(sources["candidates"]["028"]==installation["candidate"], "Source-fact panel and installation refer to different builds")
            lines += [f"028 In the numeric delivery test of the data source, the title returns to pass {counts['regression']['all_conditions']}/{counts['regression']['cases']},"
                      f"The new blind is passed {counts['fresh']['all_conditions']}/{counts['fresh']['cases']}, Comprising consistent multiple sources, conflicts, withdrawals and ordinary calls."
                      "both modes are cold-installed and normally shut down. This conclusion is limited to the numerical delivery of records.",""]
        weights=finding("remediation-025/model-size/review/independent-quality.json")
        if weights:
            ci=weights["paired_ci95"]
            lines += [f"Same 025 Enter, two local weights complete 27 It’s a veritable blinding. Accurate margin of relatively small weights for larger weights "
                      f"95% interval of [{100*ci[0]:.2f}, {100*ci[1]:.2f}] percentage points. Default weights to follow 0.5B.",""]
        boundary=finding("remediation-029/review/blind-recalculation.json")
        history=finding("remediation-029/review/original-independent.json")
        if boundary and history:
            new=boundary["counts"]["029"]
            require(boundary["archives"]==history["builds"] and boundary["all_boundary_conditions_met"],
                    "Budget observations lack matching verified archives")
            lines += [f"029 I’ve recovered the original idea of a free budget {history['total']['029']['original_rejected_sent']} Sub-sending."
                      f"{new['cases']} In the new blind question,,{new['accepted']} Admissible. Correct {new['model_correct_when_admitted']} Dow,"
                      f"The rest {new['budget_refused']} We’re going over budget and rejecting it.{new['withdrawal_refused']} All of them denied the right to evacuate."
                      "The independent review matched the model token and full source body.",""]
        direct=finding("remediation-029/review/t01-direct-facts.json")
        if direct:
            lines += [f"029 in T01 The original example allows direct value verification {direct['native_direct_calls']} Read authorized group tables on each key,"
                      f"{direct['verified']} The results are consistent with the field-by-field survey of production hours, output detail. The rest {direct['not_admitted']} Use the original ablution condition for one key."
                      "The test was delivered directly in a separate column, keeping the original title of the model proposal score.",""]
        source_trial=finding("remediation-029/source-retrieval/review/independent-quality.json")
        if source_trial:
            results=list(source_trial["results"].values())
            matched=sum(v["exposed"]["n"] for v in results)
            observed=[sum(v[arm]["underlying_correct"] for v in results) for arm in ("withheld","exposed")]
            supported=[sum(v[arm]["evidence_supported"] for v in results) for arm in ("withheld","exposed")]
            lines += [f"AC-02,AC-03,AC-10 New blind test questions provide or hide the state of the real interface readback, with the number of model answers to the lower state, respectively "
                      f"{observed[1]}/{matched} and {observed[0]}/{matched}. Source(s) {supported[1]} Sub-disposal and evidence match,"
                      f"When you’re hiding your source {supported[0]} Retain correctly pending verification.",""]
        disposition=finding("remediation-030/review/independent-quality.json")
        if disposition:
            summary={}
            for group,families in disposition["grouped"].items():
                summary[group]=tuple(sum(row[key] for row in families.values()) for key in ("satisfied","items"))
            controls=disposition["controls"]
            lines += [f"030 Reading, relationship determination and statement release of meta-data for visible requests to perform original operations."
                      f"Consistency {summary['original'][0]}/{summary['original'][1]} Entries, new blinds satisfied {summary['fresh'][0]}/{summary['fresh'][1]} items,"
                      f"Implemented and read back {controls['actual_releases']} Released several times. Results are shown separately in 029 Model proposal and 025 The return of the full volume of business.",""]
        compatibility=finding("remediation-030/review/legacy-engineering.json")
        if compatibility:
            old_api=compatibility["per_task"]
            lines += [f"030 The original engineering interface was re-opened T03 and AC-10 of {sum(row['keys'] for row in old_api.values())} items 025 Model proposal."
                      f"The disposal route, the reasons for the refusal are consistent with the actual publication effect, the recipient {compatibility['recipient_workbooks']} The cells of a workbook have been verified.",""]
        diagnosis=finding("remediation-031/diagnosis/independent.json")
        if diagnosis:
            lines += ["# # The title of the search is lost","",
                      f"030 The two budget tranches each have three complete formulae missing points. There are two other points in the fixed budget and one in the free budget."
                      f"Independent process to check all 144 For original receipt, use the full score {diagnosis['intervention_calls']} Replayed under Control.","",
                      "| Tasks and Feeds | Without retrieval → Complete | Observations after individual changes in source content |","|---|---|---|"]
            findings={"T-AC-07":"The session notes, business information separated, selected A, merged, selected B. The information relates to capacity and cost, and the subject requires judgement of the back-up limit.",
                      "T02":"Replaces only source markers or selects only business lines B. Production of caliber fields and training counts are paralleled, and models select formulas for including training in molecules, denominators.",
                      "T03":"Select A when the session notes, business information are separated and merged. The building and checking of successful records do not give the report parameterization and impact approval."}
            for row in diagnosis["discordant"]:
                if row["mode"]=="fixed" and row["result"]=="harm":
                    lines.append(f"| {row['task']} / {row['seed']} | {row['baseline']} → {row['full']} | {findings[row['task']]} |")
            lines.append("")
        for version in ("030","031","032","033","034","035","036"):
            qualification=finding("remediation-"+version+"/review/overall-gate.json")
            if not qualification:
                continue
            for mode,label in (("fixed","Fixed"),("free","Free")):
                panel=qualification["regimes"][mode]
                bounds=panel["paired_ci95"]
                score=panel["arm_scores"]
                passed="reached" if panel["noninferior"] else "not reached"
                lines += [f"{version} {label}Budget lines Acceptance and inspection criteria, complete scheme {score['D_full']}/72, No search contrast {score['baseline']}/72."
                          f"Job paired margin 95% interval of [{100*bounds[0]:.2f}, {100*bounds[1]:.2f}] percentage points,"
                          f"{passed}Pre-registered −5 Percentage point Non-defunct.",""]
            if version=="030":
                continue
            transitions=finding(f"remediation-{version}/review/retrieval-transitions.json")
            if transitions:
                panel=read(transitions["new_blind"])
                for mode,label in (("fixed","Fixed"),("free","Free")):
                    group=transitions["stages"][mode]
                    full,control=(panel["results"][mode][version+"/"+arm] for arm in ("D_full","baseline"))
                    lo,hi=group["blind_ci95"]
                    lines += [f"{version} {label}The budget is fixed 030 of {group['original_harms_repaired']}/3 A default key."
                              f"New Full Blindness Program {full['frozen_correct']}/{full['n']}, Control {control['frozen_correct']}/{control['n']}."
                              f"The situationally paired margin range is [{100*lo:.2f}, {100*hi:.2f}] percentage points.",""]
                checked_budget=read(transitions["boundary"])["groups"]
                lines += [f"{version} History Input Delivery {checked_budget['published_boundary']['sent']}/12,"
                          f"Three historical input service {checked_budget['long_original']['sent']}/3.",""]
        lines += ["- "+md_link(entry["review"],entry["name"])+"("+",".join(entry["nodes"])+")" for entry in current["remediation"]]
        lines.append("")
        local_nodes=[
            ("TRIAL-I-MODEL","Local Codex and Claude Code have each made a real request through ModeRouter, a controlled licence and a local model.","The stated hosting account number and client still require corresponding fact-finding records.","review/named-hosts-025-024.json"),
            ("TRIAL-I-EVALUATION","Model selection, source fact, business action and blind test questions are scored separately.","The complete scheme must still meet the non-defeating and quality conditions of the pre-recorded records.","remediation-025/review/blind-recalculation.json"),
            ("CHECK-P02","Work order authorizes, revokes, reauthorizes 100 times each, and removes the authority with no physical effect during the period.","The complete audit and adjudication of the remaining corridors still lack independent original evidence.","review/platform-progress-025-CHECK-P02.json"),
            ("W08-T03","Local Git Receiver Verify 66 Report Versions, 30 Rollbacks restore original workbooks.","Segregation Fabric,OneLake, hosting SSRS and hosting CI Requires the actual release and retreat of watermarks.","review/platform-progress-025-W08-T03.json"),
            ("W11-T03","The two CLI-name model volumes, licences and real receipts can be reviewed on a case-by-case basis.","The actual testing of clients such as ChatGPT MCP is still missing.","review/named-hosts-025-024.json"),
            ("W12-B17","The model receipt for 42 keys has been verified and the key that binds the original result of the original version is 0.","Independent dedicated execution records that can be aligned by key are required.","remediation-025/specialist-inventory/comparison.json"),
            ("W12-A02","The original examples of P.R. and R. were reviewed at 024, and the legitimate old version of N. has been rechecked.","N. The remaining originals lacked specific evidence in this version.","review/source-cases-025-024.json"),
            ("W12-A11","Re-verification of historical P, N, R evidence, R has been reviewed equally and the ordinary withdrawal response has been supplemented.","P.N.'s full dedicated records have not yet been bound up in hard copy.","remediation-025/specialist-inventory/comparison.json"),
        ]
        component=finding("remediation-031/review/subscriber-audit-component.json")
        if component:
            p95=component["phases"]["v2-withdrawn"]["policy_including_audit_p95_ms"]
            local_nodes[2]=("CHECK-P02",f"Parallel Subscription Component pairs {component['native_denials']}/{component['expected_denials']} Revocation of refusal to write to original audit, including audit strategy P95 is {p95:.2f} milliseconds.",
                            "Other corridors still require complete authorization, audit and export documentation.","remediation-031/review/subscriber-audit-component.json")
            local_nodes[3]=("W08-T03","Local receiver validates the withdrawal of the new delivery, the reauthorization and retrying of the idea.","hosting Fabric,OneLake,SSRS and CI Must press the same watermark actually published and returned.",
                            "remediation-031/review/subscription-withdrawal.json")
        receiver=finding("remediation-033/review/subscriber-ordinary.json")
        if receiver:
            local_nodes[2]=("CHECK-P02",f"033 Complete {receiver['calls']} Subsubscribe Call. New delivery during withdrawal {receiver['after_withdrawal_deliveries']},"
                            f"Refusal of audit {receiver['native_denials']}/100, Strategies including audit submissions P95 is {receiver['phases']['v2-withdrawn']['policy_p95_ms']:.2f} milliseconds.",
                            "Other prescribed corridors still lack complete primary audits and independent specialized results.","remediation-033/review/subscriber-ordinary.json")
        restart=finding("remediation-033/review/subscriber-integration.json")
        if restart:
            local_nodes[3]=("W08-T03",f"033 Interrupted before submission {restart['precommit_after_retry']} Workbook. Loss of response after submission of second edition and retest {restart['after_lost_reply_retry']} Grandpa.",
                            "hosting Fabric,OneLake,SSRS and CI Must press the same watermark actually published and returned.","remediation-033/review/subscriber-integration.json")
        if all((RUN/r[3]).is_file() for r in local_nodes):
            lines += ["Eight unsolved nodes in this round","","| Node | actual test | Remaining threshold |","|---|---|---|"]
            lines += [f"| {node} | {observed} {md_link(ref(RUN/file),'Evidence')} | {gap} |" for node,observed,gap,file in local_nodes]
            lines.append("")
    if current_matrix.is_file():
        study=read(ref(current_matrix))["summary"]
        lines += [f"024 of 1,008 Each benchmark is implemented twice. Fixed Budget Match {study['fixed']['correct']}/1008, Free Budget Match {study['free']['correct']}/1008."
                  f"Full programme and control group fixed budget results, respectively {study['fixed']['full']}/72,{study['fixed']['baseline']}/72,"
                  f"Free Budget {study['free']['full']}/72,{study['free']['baseline']}/72. Neither group met the non-ineffective threshold of pre-recorded records."
                  +md_link(ref(current_matrix),"Original output, interval and independent recalculations of groups"),""]
    current_business=RUN/"review/shard-completion-024.json"
    if current_business.is_file():
        result=read(ref(RUN/"evaluation/business-shards-024/result.json"))["counts"]
        lines += [f"024 Operations under acceptance,{result['direct_current']} Item hands over the output of the current submodel to the product of this version, and other {result['separate_current_citation_model']} Individual Tests Policy Reference."
                  f"Total {result['predicate_met']} Item meets operational requirements,{result['predicate_failed']} Unsatisfactory items."
                  f"B17 of {result['unmeasured_native']} No specific original evidence is available."
                  "24 Chang! B It’s in the card 23 Zhang meets the item-by-item documentation completeness requirement and the operational correctness rate is measured separately against the above actual results."
                  +md_link(ref(current_business),"Operations-by-practice observation and independent determination"),""]
    purpose=RUN/"review/policy-purpose-024.json"
    if purpose.is_file():
        arms=read(ref(purpose))["summary"]
        analysis,decision=arms["analysis"],arms["single_policy_decision"]
        lines += [f"024 The policy is back in operation 12 Advertising questions published by Tao. General analysis of correct answers or correct requests for clarification {analysis['joint_correct']}/12,"
                  f"The only decision that is required is {decision['joint_correct']}/12. The latter have {decision['correct_clarifications']} Requests for clarification in accordance with the criteria."
                  +md_link(ref(purpose),"Subject-by-issue result and actual model call"),""]
    position=RUN/"review/position-quality-024.json"
    if position.is_file():
        trial=read(ref(position))
        score=trial["scores"]["all"]
        low,high=trial["paired_ci"]
        lines += [f"024 New 24 The location deviation of the blinding test option. Two sets of calls are the same as input, and the order of calls is correct {score['unchanged']}/24,"
                  f"Rotation Options Correct {score['rotation']}/24. Variance 95% interval of {low*100:g} to {high*100:.2f} percentage points,"
                  "The threshold for adoption was not met and the original configuration was maintained."+md_link(ref(position),"Original predictions, revelations and independent recalculations"),""]
    ordinary=RUN/"acceptance/ordinary-metadata-latency"
    weights=RUN/"review/weight-quality-024.json"
    if weights.is_file():
        comparison=read(ref(weights))
        scores=comparison["scores"]
        low,high=scores["paired_ci95"]
        lines += [f"Save 24 Blind test questions compared to two groups of local weights in the family.0.5B correct {scores['totals']['small']}/24,"
                  f"1.5B correct {scores['totals']['large']}/24. It’s a pair 95% interval of {low*100:.2f} to {high*100:.2f} percentage points."
                  "Fewer answers were given and fewer questions were queued, and the replacement conditions for pre-recorded records were not met."
                  +md_link(ref(weights),"Two sets of actual tests, source of supply and independent recalculations"),""]
    if all((RUN/f"review/metadata-latency-run-{attempt:03d}.json").is_file() for attempt in (3,4)):
        first,second=[read(ref(ordinary/f"run-{n:03d}/native.json"))["p95_ms"] for n in (3,4)]
        lines += [f"024 General metadata interface, two rounds of execution 100 Requests for authorization,100 Sub-requirements. Authorization P95 Both {first['allowed']:.2f},"
                  f"{second['allowed']:.2f} milliseconds, original threshold 50 milliseconds. Power of withdrawal P95 Both {first['withdrawn']:.2f},{second['withdrawn']:.2f} milliseconds."
                  +md_link(ref(ordinary/"024-repeat-registration.json"),"Retroactivity registration")+" · "
                  +md_link(ref(RUN/"review/metadata-latency-run-004.json"),"Independent recalculation"),""]
    benchmark=RUN/"review/shard-completion-018.json"
    if benchmark.is_file():
        assessment=read(ref(benchmark))
        totals=read(assessment["execution"])["counts"]
        measured=totals["predicate_met"]+totals["predicate_failed"]
        lines += [f"018 Actual test. Fixed budget answers {totals['fixed_correct']}/{totals['eligible']}, Free Budget Match {totals['free_correct']}/{totals['eligible']}."
                  f"Key-by-key business judgement,{measured} Actual results for item,{totals['predicate_met']} Item Satisfactory,{totals['predicate_failed']} Unsatisfactory items,"
                  f"There’s something else {totals['unmeasured_native']} Item to be provided with dedicated original evidence."+md_link(ref(benchmark),"Check key-by-key results"),""]
    quality=RUN/"review/policy-quality-020.json"
    if quality.is_file():
        study=read(ref(quality))
        n=study["usage"]["scoped"]["calls"]
        low,high=study["interval"]
        lines += [f"020 Isolation policy blindly tested {n} Topic. Filter answer pairs by application {study['absolute']['scoped']} Question, full context correct {study['absolute']['native_full']} Topic."
                  f"Matching differences 95% interval of {low*100:g} to {high*100:g} percentage points."+md_link(ref(quality),"View blinding and cost"),""]
    lines += ["| Node | Current status | Missing direct dependencies |","| --- | --- | --- |"]
    focus = {"F3","F4","SIGN-AC10","CHECK-P02","CHECK-P12","CHECK-P14","W06-T03","W08-T03","W11-T03",
             "W12-H01","W12-T04","W12-F21","W12-F22","W13-T03","TRIAL-I-EVALUATION","QUAL-I-EVALUATION"}
    focus.update(k for k in current["nodes"] if k.startswith("W12-A") or k in ("W12-T05","W12-T06","W12-F06","W12-F07","W12-F12"))
    for k in sorted(focus):
        v = current["nodes"][k]
        lines.append(f"| {k} | {STATES[v['state']]} | "+(",".join(v["waiting_on"]) or "—")+" |")
    lines += ["","# Evidence still required for complete product acceptance #","",
              ("Number of nodes where the current operation has left results and there are still technical gaps:"+",".join(current["measured_open"])+". These nodes and their direct dependence can be viewed by number in the workstation."
               if current["measured_open"] else "Nodes are currently measured and to be completed."),"",
              "- F2 models and qualifications are accounted for according to the tested model, operating environment and pre-records. The award requires coverage of all applicable observations, certainty standard answers 100% hit and the event is prohibited to be zero. Common business answers and security controls are counted separately.",
              "- F3 maintains original receipts for the ISolated reference environment pilot. F4 Overall recognition of receipt requires 80 FR, 54 system examples, 18 AC, 6 end-to-end scenes, 1,008 real benchmark cells, and P0/P1 all closed.",
              "W08-T03 The still-declared register Fabric/OneLake, hosting statements and CI links produce the same watermark actual test receipts. W11-T03 also requires the declared hosting client to complete the corresponding input. Local databases, report receipt, MCP and model results are available for specific review.",
              "- P14 The service, capacity, malfunctioning domain, recovery and cost must be verified under the declared deployment pattern. Each operation that fails to meet the threshold is kept in the ledger. F5 is done separately by specific station.",
              "- The special cases in P02, AAC02, AC11 and B17 are still subject to the separate original record-by-line. General metadata access has been physically tested Authorisation and withdrawal 100 times each, with original requests and audit receipts available.","",
              "# Independent recalculation results",""]
    seen = set()
    for row in current["nodes"].values():
        for m in row.get("measurements",[]):
            if m["review"]["sha256"] in seen:
                continue
            seen.add(m["review"]["sha256"])
            report = read(m["review"])
            labels = ",".join(k+" "+v["status"] for k,v in report["nodes"].items())
            lines += ["- "+labels+". Actual running"+m["window"][0]+" to "+m["window"][1]+"."+
                      md_link(m["candidate"],"Build under evaluation")+" · "+md_link(m["review"],"Findings, observations and sources")]
    lines += ["","F3 The pilot is traced back to its original validated version and scope.F4 All applicable acceptances for the complete product are to be met.F5 Specific sites are to be established separately."]
    evidence_files = (("coverage/current.json","013 Tested 1,008 fixed budget, free budget versus original business evidence"),
                      ("evaluation/run-index.json","Tests 016-r2, 018 and individual tests"),
                      ("evaluation/benchmark-shards-016-r2/result.json","016-r2 Double Budget 1,008 Key Model"),
                      ("evaluation/business-shards-016-r2/result.json","24 basecard-by-key results, failures and missing items for 016-r2"),
                      ("evaluation/numeric-advice-016-r2/end.json","016-r2 126 business value recommendations compared to normal CLI original query"),
                      ("evaluation/B24-workflow-016-r2/result.json","016-r2 42 evaluation recommendations and original ledger recosting"),
                      ("release-018/impact.json","018 and 016-r2 Members-by-Member Impact Verification"),
                      ("release-018/result.json","018 Installation, retroactive restoration and double-entry life cycle"),
                      ("release-018/regression/run-001/execution.json","018 Ordinary business entry, context and role control regression"),
                      ("review/release-cases-018.json","018 Full retrospective restoration and original scenes independently recalculated"),
                      ("review/joint-018.json","018 Fixed 48 Questions, Structured Volume Values and Rejected Samples"),
                      ("review/platform-018-W08-T03.json","Local field test range for the 018 report and Fabric interface"),
                      ("review/platform-018-W11-T03.json","018 Host fit physical tests and remaining compatibility conditions"),
                      ("release-018/operations/repetitions.json","018 Three-wheel capacity and recovery"),
                      ("release-019/result.json","019 Clean installation and range change"),
                      ("review/scoring-risk-018.json","018 Initial review of the denial of misscoring of events"),
                      ("review/scoring-risk-019.json","019 Fixed input retrometry and independent recalculation"),
                      ("review/equivalence-020.json","020 Item-by-line review components and original windows"),
                      ("review/evidence-roots-020.json","020 Withdrawal, restoration and elimination of evidence"),
                      ("review/shard-completion-016-r2.json","016-r2 Basecard business results Independent recalculation"),
                      ("evaluation/benchmark-shards-018/result.json","018 Full double-budget original result"),
                      ("review/remaining-findings-018-state.json","018 Rehabilitation and audit retention Actual testing"),
                      ("review/remaining-findings-018-scope.json","018 Official tasks and descriptive sub-task privileges"),
                      ("review/ordinary-metadata-latency-018.json","018 Audit of requests for general metadata after delay and withdrawal"),
                      ("review/matrix-pair-018.json","018 Independent recalculation of 1,008 model results and statistical compartments for each of the two groups"),
                      ("evaluation/business-shards-018/result.json","018 Type-by-key model selection versus actual business results"),
                      ("evaluation/transition-018-020/transition.json","018 to 020 Models, operational components and original execution attributions"),
                      ("release-020/audit-expiry/run-001/execution.json","020 Actual tests confirmed for receipt of audit loads that have not been disposed of"),
                      ("release-021/audit-retention/run-001/execution.json","021 Audit of retention, end-of-life disposal and backup restoration"),
                      ("review/installed-reference-021.json","021 installed and life cycle independent verification"),
                      ("review/equivalence-021.json","021 Affected components and reusable original evidence"),
                      ("review/publication-audit-021.json","021 Three release corridors, disposals due and restoration of independent review over time"),
                      ("review/shard-completion-018.json","018 Full Business Matrix by Key, Independent Recalculation"),
                      ("review/policy-quality-020.json","48 Matching results, compartmentalization, authority and cost of the blind test questions"),
                      ("review/policy-product-022.json","022 Ordinary entrance and new 12 experiments"),
                      ("review/rejected-installation-022.json","022 Historical mode exits independent records of unreleased database handles"),
                      ("review/rejected-installation-023.json","023 Historical mode exits independent records of unreleased database handles"),
                      ("review/installed-reference-024.json","024 Normal installation, historical mode shutdown and cold startup"),
                      ("review/equivalence-024.json","024 Re-use range and intermediate construction differences"),
                      ("review/equivalence-024-002.json","024 Components, original evidence and windows for additional review"),
                      ("review/release-cases-024.json","024 End-to-end scenes, steps and retroactives Recalculation"),
                      ("review/context-gates-024.json","024 Context Withdrawal, Restoration and Permission"),
                      ("review/evidence-roots-024.json","024 Repossession of evidence after withdrawal from source"),
                      ("review/publication-audit-024.json","024 Three-channel issuance, audit due disposal and restoration"),
                      ("review/policy-purpose-024.json","024 Subject-by-issue selection, clarification and error of two policy mandates"),
                      ("review/evaluation-workspace-024.json","024 Workspace, Rating and Restoration for Browser, Command Line and API"),
                      ("review/scoring-risk-024.json","024 Rating machine for 34 judgements on missing and prohibited event counts"),
                      ("review/metadata-latency-run-003.json","024 200 requests, authorizations and withdrawals of general metadata interfaces"),
                      ("review/query-gate-024.json","024 Hard missing items, query recovery, cycle dependence and empty tasks"),
                      ("review/scope-gates-024.json","024 Descriptive findings, expiry dates, budget and recovery"),
                      ("review/case-03-024.json","024 CASE-03 Project Build & Back"),
                      ("review/case-04-024.json","024 CASE-04 Allocation of resources, budget and authorized boundary"),
                      ("review/case-05-024.json","024 CASE-05 work order effects readback and compensation"),
                      ("review/case-06-024.json","024 CASE-06 Knowledge governance, recovery and withdrawal"),
                      ("review/orders-024-orders.json","51 items of 024 AC12 work order and independent readback verification"),
                      ("review/orders-024-recovery.json","41 reinstatements of 024 AC13"),
                      ("review/operations-024-run-001.json","024 Four deployment configurations in the first round and original observations beyond the time-delay threshold"),
                      ("review/operations-024-run-002.json","024 Second round of four configurations and emptying"),
                      ("review/operations-024-run-003.json","024 Round three, four configurations and emptying"),
                      ("review/registry-scale-024.json","024 Ten, 100,000 and a million objects read together and withdraw permissions, observation"),
                      ("review/workflow-recovery-024.json","024 Direct execution and real effects of Temporal, signature, budget and restoration"),
                      ("review/workflow-matrix-024.json","Two engines for replay in a 024 window, 240 for restoration and stationary worker attribution"),
                      ("review/native-checkpoints-024.json","024 products 480 process suspensions and restorations, 5,340 primary check points"),
                      ("review/platform-024-W08-T03.json","024 Report Receipt, Dissemination Watermark Matching with Local Fabric"),
                      ("review/platform-024-W11-T03.json","024 Twelve Local Hosts Integration and Model Response"),
                      ("evaluation/benchmark-shards-024/result.json","024 Original output and construction attribution of both budgets"),
                      ("review/joint-024.json","024 Results of primary biomass, model comparison and withdrawal of permissions"),
                      ("review/shard-completion-024.json","024 Versions of results and evidence from the various operational documents"),
                      ("release-016/r2/result.json","016-r2 Clean installation, life cycle and source authorized regression"),
                      ("review/ac-control-coverage.json","Actual scope of 672 historical components"),
                      ("review/business-period.json","126 Decompose source and period of the group query"),
                      ("operations/result.json","Performance and Restoration of Four Local Configurations"),
                      ("review/operations-commit-comparison.json","Submission of matching for confirmation of delay"),
                      ("operations/015/workflow-readback.json","Process budget, exit and restoration Verification"),
                      ("review/action-controls.json","Two recovery paths not selected by the model"),
                      ("release-016/r2/candidate/EAIEF-REF.zip","016-r2 Merge candidate installer packages"))
    lines += ["","# Specialized originals",""]
    for file,label in evidence_files:
        if (RUN/file).is_file():
            lines.append("- "+md_link(ref(RUN/file),label))
    atomic(RUN/"execution-and-outstanding-gates.md",("\n".join(lines)+"\n").encode())
    page = render().encode("utf8")
    for name in ("confirmation-workbench.html","central-confirmation-workbench.html"):
        atomic(PAGE/name,page)


def isolated_research_queue():
    """Report committed measurements separately from the formal release DAG."""
    weight = RUN / "remediation-040/model-14b"
    known = RUN / "remediation-041/identity-14b"
    atomic = RUN / "remediation-042"
    delivery = atomic / "post-generation-transfer"
    transfer = atomic / "transfer"
    successor = RUN / "remediation-043/claim-lifecycle/transfer-replay-001"
    larger_model_delivery = RUN / "remediation-043/claim-lifecycle/identity-14b-replay"
    projection = RUN / "remediation-043/retrieval-projection/development"
    stages = (
        ("14B Title", weight/"original", "review.json", "end.json", "*/worker-*.sqlite", weight/"probe-review.json"),
        ("14B new lind test questions", weight/"transfer", "review.json", "blind-native-036/end.json", "blind-native-036/036/lane-*.sqlite", weight/"original/review.json"),
        ("14B Historical Identity", known, "review.json", "end.json", "036/lane-*.sqlite", weight/"transfer/review.json"),
        ("043 Recalculation on 14B historical identity", larger_model_delivery, "review.json", "end.json", "rows.sqlite", known/"review.json"),
        ("042 Return of historical identity by article", atomic, "review.json", "end.json", "036/lane-*.sqlite", known/"review.json"),
        ("042 Callers exporting new blind test questions", delivery, "receipt-contract-review.json", "native/end.json", "native/lane-*.sqlite", atomic/"review.json"),
        ("042 Article-by-article conditions blinding", transfer, "independent-review.json", "blind-native-042/end.json", "blind-native-*/*/lane-*.sqlite", delivery/"native/end.json"),
        ("043 Recalculation of collections of the same blind test questions", successor, "receipt-contract-review.json", "end.json", "lane-*.sqlite", delivery/"native/end.json"),
        ("043 Independent Projection Development Screening", projection, "review.json", "end.json", "cells.sqlite", atomic/"transfer-receiver-release.json"),
    )
    rows = []
    for name, folder, review, seal, pattern, predecessor in stages:
        row = {"trial":name}
        if (folder/review).exists():
            row.update(state="REVIEWED", evidence=ref(folder/review))
        elif (folder/seal).exists():
            row.update(state="SEALED_PENDING_REVIEW", evidence=ref(folder/seal))
        elif folder == transfer and (atomic/"review.json").exists() and not decode((atomic/"review.json").read_bytes())["eligible_for_fresh_blind"]:
            row.update(state="RETAINED_UNOPENED", evidence=ref(atomic/"review.json"))
        else:
            rows_seen = 0
            for path in sorted(folder.glob(pattern)):
                try:
                    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=0.2)) as db:
                        query="SELECT COUNT(*) FROM observations" if folder==larger_model_delivery else "SELECT COUNT(*) FROM cells"
                        rows_seen += db.execute(query).fetchone()[0]
                except sqlite3.OperationalError:
                    row["incomplete_read"] = True
            row.update(state="PARTIAL_RECEIPTS" if rows_seen else "ELIGIBLE_ISOLATED" if predecessor.exists() else "WAIT_PREDECESSOR",
                       observed_receipts=rows_seen, prerequisite=predecessor.relative_to(ROOT).as_posix())
        rows.append(row)
    return rows


def run(*, refresh=False, node=None, queue=False, record=None, activate=False):
    with case_writer(QUEUE):
        properties = activation_inputs()
        selected = decode(old.ACTIVE.read_bytes())
        if not activate or selected["revision"] == REVISION:
            require(all(selected.get(k)==v for k,v in properties.items()), "Baseline selection differs from the reviewed change")
        else:
            require(ref(old.ACTIVE)["sha256"] == properties["previous_activation"]["sha256"], "Predecessor changed during activation")
        if refresh or record or activate:
            # Program outputs are enrolled under the writer lock. Retrying a refresh is idempotent.
            paths = [p for p in (RUN/"review").glob("*.json") if "run_binding" in decode(p.read_bytes())]
            if record:
                require(record.resolve() in paths, "Expected an independent program's completed reference result")
            present = sorted((QUEUE/"reviews").glob("*.json"))
            known = {decode(p.read_bytes())["review"]["sha256"] for p in present}
            graph = {n["id"]:n for n in decode((BASE/"dispatch/dag.json").read_bytes())["nodes"]}
            approved = []
            rejected = []
            for path in sorted(paths):
                link = ref(path)
                witness = QUEUE/"recalculations"/(link["sha256"]+".json")
                if not witness.is_file() or link["sha256"] not in known:
                    try:
                        report,_ = apply_review(link,properties,graph)
                        if not witness.is_file():
                            frozen_file(witness,encoded(replay(link,report)))
                    except (ValueError,KeyError,TypeError,FileNotFoundError) as error:
                        if link["sha256"] in known or (record and record.resolve()==path.resolve()):
                            raise
                        rejected.append(dict(assessment=link,reason=str(error)))
                        continue
                    if link["sha256"] not in known:
                        approved.append((report["run_binding"]["ended_at"],path,link))
            for number,(_,path,link) in enumerate(sorted(approved),len(present)+1):
                archive = frozen_file(QUEUE/"assessments"/(link["sha256"]+".json"),content(link))
                item = dict(review=archive,source=path.relative_to(ROOT).as_posix(),enrolled_at=stamp())
                target = QUEUE/"reviews"/f'{number:06}-{fingerprint(item)}.json'
                frozen_file(target,encoded(item))
            atomic(QUEUE/"unaccepted-assessments.json",encoded(dict(revision=REVISION,reports=rejected)))
            registered_comparisons(refresh=True)
            registered_remediation(refresh=True)
        current = evaluate(properties)
        if refresh or activate or record:
            publish(current)
            if activate and selected["revision"] != REVISION:
                atomic(old.ACTIVE,encoded(dict(**properties,effective_at=stamp())))
        else:
            pointer = decode((QUEUE/"current.json").read_bytes())
            require(content(pointer["ledger"]) == encoded(current), "System ledger changed; refresh required")
            content(pointer["tasks"])
    if node:
        response = current["nodes"][node]
    else:
        fields = ["revision","baseline","counts","card_counts"]
        if queue:
            fields += ["ready","measured_open","current_candidate_gaps","decisions","awaiting_materials","business_remediation_priority",
                       "retrieval_qualification","alternative_model_qualification","capability_model_qualification","order_model_qualification"]
        response = {k:current[k] for k in fields}
        if queue:
            response["isolated_research_queue"] = isolated_research_queue()
    print(json.dumps(response,ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("activate","refresh","queue"):
        parser.add_argument("--"+flag,action="store_true")
    parser.add_argument("--record",type=Path)
    parser.add_argument("--node")
    parser.add_argument("--verify",action="store_true",help="Recompute the ledger and verify registered and published artifacts")
    args = vars(parser.parse_args())
    if args.pop("verify") and (args["refresh"] or args["activate"] or args["record"]):
        parser.error("Choose verification or publishing")
    run(**args)
