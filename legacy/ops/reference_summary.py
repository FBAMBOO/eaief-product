"""Publish a current evidence index for the formal change and reference-product gates."""
from pathlib import Path
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from reference_dispatch import ACTIVE, QUEUE, REV, ROOT, RUN, atomic, decode, encoded, read, ref
from snapshot_reference_frontier import accepted_owner_result, pending_material_groups


def write_summary():
    latest = decode((QUEUE/"current.json").read_bytes())
    state = read(latest["ledger"])
    controls = ROOT/"evidence/revised-generic/20261130/f4"
    matrix = decode((controls/"f4-readback.json").read_bytes())
    system = decode((RUN/"system-acceptance.json").read_bytes())
    report = decode((RUN/"report-lifecycle-002/summary.json").read_bytes())
    cases = system["technical_counts"]
    verified = {
        "baseline":ACTIVE, "standards":REV/"acceptance.json", "task_cards":REV/"tasks/session_cards.json",
        "dispatch":ROOT/latest["ledger"]["path"],"task_ledger":ROOT/latest["tasks"]["path"],
        "product_004":RUN/"reference-product-004/EAIEF-REF.zip",
        "clean_install":RUN/"admission/local-observations/distribution-004.json",
        "prior_pilot":RUN/"pilot-independent-review-003/review.json",
        "matrix":controls/"f4-readback.json","per_key":controls/"registered-keys.jsonl.gz",
        "F4_control_review":RUN/"f4-controls-independent-002/review.json",
        "original_cases_and_adoption":RUN/"system-acceptance.json",
        "qualifications":RUN/"qualification-matrix-002/nodes.json",
        "deployment_trials":RUN/"deploy-profiles-001/independent-review.json",
        "report_subscriptions":RUN/"report-lifecycle-independent-002/review.json",
        "delivery_retry":RUN/"subscription-crash-independent-001/review.json",
        "budget_regimes":controls/"budget-regimes/summary.json","empty_inputs":controls/"native-advice-readback.json",
        "Q06":RUN/"admission/Q06-CR004-BLIND-001/independent-custody-readback.json",
        "pending_roles_and_thresholds":RUN/"admission/Q06-CR004-BLIND-001/threshold-and-role-intake.json",
        "admission":RUN/"admission/reference-admission.json",
    }
    builds = sorted(RUN.glob("reference-product-*/build.json"))
    build = builds[-1]
    manifest = decode(build.read_bytes())
    product = build.parent/"EAIEF-REF.zip"
    assert ref(product)["sha256"] == manifest["candidate_sha256"]
    version = build.parent.name.rsplit("-",1)[-1]
    verified.update(product=product,build=build)
    for name, path in {
        "source_regression":RUN/"source-shared-regression-002/binding-006.json",
        "source_impact_006":RUN/"source-impact-006/impact.json",
        "knowledge_impact_007":RUN/"knowledge-impact-007/impact.json",
        "period_impact_008":RUN/"period-impact-008/impact.json",
        "current_install":RUN/("admission/local-observations/distribution-"+version+".json"),
        "current_views":RUN/("admission/local-observations/views-"+version+"-current.json"),
        "budget_snapshot":controls/"budget-regimes/immutable-main-review.json",
        "all_source_cards":RUN/"admission/w04-sources-005/complete-retest/W04-I01/source-matrix.json",
        "source_catalog":RUN/"admission/catalog-discovery-006/run-001/independent-measurement.json",
        "knowledge_restore":RUN/"knowledge-whole-independent-001/normal-restore-007.json",
        "vendor_hosts":RUN/"admission/vendor-chat-008/independent-native-readback.json",
        "gate_review_008":RUN/"gate-exit-008/intake-review.json",
        "capability_ids":RUN/"admission/paired-pilot-008/run-002/independent-capability-correction.json",
        "f3_applicability":RUN/"gate-exit-008/f3-applicability.json",
        "paired_pilot":RUN/"admission/paired-pilot-008/run-002/wholeqa-source-identity.json",
        "clock_validation":RUN/"gate-exit-008/qualification-clock-regression.json",
        "operations_009":RUN/"admission/operations-managed-session-009/run-001/independent-measurement.json",
        "release_impact_009":RUN/"release-impact-009/impact.json",
        "report_impact_010":RUN/"report-impact-010/independent-root.json",
        "query_impact_011":RUN/"query-archive-impact-011/impact.json",
        "portable_010":RUN/"launcher-portability-010/result.json",
        "report_watermarks":RUN/"admission/report-watermark-010/run-001/operator-summary.json",
        "F3_008_failure":RUN/"admission/paired-service-008/run-001/f3/independent-wholeqa.json",
        "F3_011_review":RUN/"admission/paired-service-011/run-001/f3/independent-wholeqa.json",
        "F3_012_review":RUN/"admission/paired-service-012/run-001/f3/independent-wholeqa.json",
        "origin_impact_012":RUN/"context-origin-impact-012/impact.json",
        "audit_011":RUN/"query-archive-impact-011/independent-reftrial.json",
        "audit_012":RUN/"context-origin-impact-012/independent-wholeqa.json",
        "old_code":RUN/"governance/historical-code-versions.json",
        "launcher_013":RUN/"launcher-shutdown-regression/impact.json",
        "release_013":RUN/"release-impact-013/impact.json",
        "action_source":RUN/"admission/action-004/independent-final-source-erratum.json",
    }.items():
        if path.is_file():
            verified[name] = path
    install = RUN/("release-impact-"+version)/"clean-install-wholeqa.json"
    if "current_install" not in verified and install.is_file():
        assert read(ref(install))["candidate"] == ref(product)
        verified["current_install"] = install
    for stage in ("F3-SLICE","ENTRY-F3","RUN-F3","F3","SIGN-AC10"):
        entry = state["nodes"][stage]
        for field in ("subject","review"):
            link = entry.get(field) or entry.get("historical_assessment",{}).get(field)
            if link:
                read(link)
                verified[stage+"_"+field] = ROOT/link["path"]
    documents = {k:ref(p) for k,p in verified.items()}
    pointers = {}
    awaiting = state.get("awaiting_materials", [])
    material_groups = pending_material_groups(state)
    adoptions = {}
    for key,row in state["nodes"].items():
        if key.startswith(("TRIAL-I-","QUAL-I-","CHECK-P")) or key in {"F3-SLICE","ENTRY-F3","RUN-F3","F3","F4","SIGN-AC10"} or key in awaiting:
            pointers[key] = {k:v for k,v in row.items() if k in {"state","waiting_on","review","subject","receipt","owner_decision","assessed_scopes","historical_assessment","historical_qualification_observation","completed_run_ledger"}}
        if key in ("F3","SIGN-AC10"):
            adoption = accepted_owner_result(row)
            if adoption:
                adoptions[key] = adoption
    f3_nodes = ("F3-SLICE", "ENTRY-F3", "RUN-F3", "F3")
    f3_status = ",".join(node + " " + pointers[node]["state"] for node in f3_nodes)
    nodes = state["nodes"]
    tree = read(ref(REV/"dispatch/dag.json"))
    criteria = {n["id"]:n for n in tree["nodes"]}
    summaries = {key:{"state":nodes[key]["state"],"required":nodes[key].get("waiting_on",[]),
                      "role":criteria[key]["role"]} for key in nodes if key.startswith(("CHECK-P","WHOLE-A"))}
    result = {"basis":state["baseline"],"track":"Complete generic product / reference environment","data":"Synthetic operational data",
              "candidate":documents["product"],"candidate_version":version,"inputs_and_results":documents,
              "task_states":state["card_counts"],"node_states":state["counts"],"ready":state["ready"],
              "decisions":state["decisions"],"gates_and_trials":pointers,"current_F2_F4_reviews":summaries,
              "awaiting_materials":awaiting,"material_groups":material_groups,"accepted_owner_results":adoptions,
              "matrix":{k:matrix[k] for k in ("public_keys","prior_native_business_keys","new_native_control_keys",
                        "new_native_control_runs","native_assertions","end_to_end_keys_with_formal_business_score")},
              "technical_case_coverage":cases,
              "report":{k:report[k] for k in ("rounds","received_deliveries","round_rollbacks","distinct_source_marks")},
              "open_F4_conditions":matrix["open_conditions"],
              "F5":"Four sites publish paths and their pre-site tasks are carried out separately."}
    atomic(RUN/"technical-summary.json",encoded(result))
    def local_path(path, text):
        return "[" + text + "](<" + Path(os.path.relpath(path,RUN)).as_posix() + ">)"
    def local(key, text):
        return local_path(ROOT / documents[key]["path"], text)
    material_rows = []
    for group in material_groups:
        material_rows.extend(["| Approved scope | Original application | Original requested window(Time zone) | Still to be achieved |",
                              "| --- | --- | --- | --- |"])
        for key, finding in group["nodes"].items():
            candidate = ROOT / finding["requested_candidate"]["path"]
            window = finding["application_window"]
            qualification = finding["qualification"]
            if isinstance(qualification, list):
                qualification = " ".join(gap["reason"] for gap in qualification)
            material_rows.append(f"| {key}({finding['owner_decision']}) | "
                                 f"{local_path(candidate, candidate.parent.name)} | "
                                 f"{window['from']} to {window['until']} | {qualification} |")
        timing = " ".join(dict.fromkeys(row["as_of_export"] for row in group["nodes"].values()))
        material_rows.extend(["", timing + group["shared_followup"] + " "
                              + local_path(ROOT/group["assessment"]["path"], "Common Supplementary Basis") + " · "
                              + local_path(ROOT/group["observations"]["path"], "Storage and technical verification"), ""])
    rows = [
        "# EAIEF Common Reference Product Implementation Results",
        "",
        "For the current revision read CR-F2-004.160 Zhang task card,588 Nodes and 2,463 The article relies on the original number."
        "Use of synthetic data for current round of business input.F5 I’ve been working on four different sites on line."
        + local("baseline","effective record") + " · " + local("task_ledger","Card-by-card book"),
        "",
        "Current reference build for installation as" + version + ", in" + str(manifest["files"]) + "A file."
        + local("product","Product package")+" · "+local("build","Difference between Build and Previous")
        + ((" · "+local("source_regression","006 of 15 Source adaptor regression")) if "source_regression" in verified else "")
        + ((" · "+local("current_install","Cleaner installation for this version")) if "current_install" in verified else ""),
        "The verified installation presupposes Windows x64, two original signing packages, and available PostgreSQL, Python, dbt, report render and validation run time. Use locally controlled accounts on an independent pilot.",
        "",
        "| Matters | Current Actual Test Results | Original artifact |","| --- | --- | --- |",
        "| F2 | 14 Grandpa ADR,14 items PoC and 8 Individual review of eligibility for the type interface."
        + ",".join(sorted(k[6:] for k,v in state["nodes"].items() if k.startswith("CHECK-P") and v["state"]=="ACCEPTED"))
        + " We’ve received the name range. | " + local("qualifications","68 PoC judgement and 24 interface nodes") + " |",
        "| F3 | CAP-01 Questions and answers for business knowledge,CAP-02 For business data analysis."
        + ("The same case-permit test of 008 has been carried out 42 observations." if "paired_pilot" in verified else "")
        + f3_status + "."
        + ("F3-SLICE and ENTRY-F3 The waiting state applies to the current window. Adopted RUN-F3 Keep running records of the original window."
           + local_path(ROOT/pointers["RUN-F3"]["completed_run_ledger"]["path"], "Original window book")
           if pointers["RUN-F3"].get("completed_run_ledger") and all(
               pointers[k]["state"].startswith("WAIT_") for k in ("F3-SLICE","ENTRY-F3")) else "")
        + " | " + " · ".join(local(k,t) for k,t in
              (("prior_pilot","004 Original pilot"),("paired_pilot","Same example as original"),("capability_ids","Number check"),
               ("f3_applicability","Pilot application threshold"),("F3-SLICE_review","Slice"),("ENTRY-F3_review","Could not close temporary folder: %s"),
               ("F3_008_failure","008 Pilot Amendment"),("F3_011_review","011 Pilot independent opinion"),("F3_012_review","012 Pilot independent opinion"),("RUN-F3_review","Current valid conclusions"),("F3_review","Phase signing and receipt")) if k in verified) + " |",
        *(["| Phased search for evidence | 012 The original plan, context, acceptance criteria, directory authorization, version vector and SQL Save to Local Controlled History Library. Once completed, re-open the independent process by executing the top. | "
           +local("origin_impact_012","Original input for 126 keys Recalculation")+" |"] if "origin_impact_012" in verified else []),
        "| F4 Systems and scenes | 54 Example of system 18 items AC,6 One scene 126 Step."
        f"of which {cases['SCOPED_OBSERVATIONS']} Examples of systems with well-known observations,{cases['PARTIAL']} There’s still no independent, dedicated security evidence. | "
        + local("original_cases_and_adoption","Case-by-case assertions, evidence and receipt") + " |",
        "| F4 Benchmark | 1,008 All open benchmark keys have real models, receipt and at least one primary business or component observation,"
        f"One of which is a round run {matrix['new_native_control_keys']} Keys. Full business rating received {matrix['end_to_end_keys_with_formal_business_score']} Keys. | "
        + local("matrix","Deleting and Mass") + " · " + local("per_key","Original Key by Key") + " |",
        f"| Report and Recovery | 004 Total {report['rounds']} a watermark,{report['received_deliveries']} Entities received and {report['round_rollbacks']} ♪ And then roll back ♪. Four separate deployment templates completed 260 Inspections. | "
        + local("report_subscriptions","Report and Subscriptions") + " · " + local("deployment_trials","Four deployment templates") + " |",
        "| Model empty input | Fixed-to-free read-the-budget run 1,008 Once, both groups 72 Miscalculation of the draft submodel."
        "The real product’s end to this 144 Return every time to be verified,144 Every valid comparison gives the source. | "
        + local("empty_inputs","Replay the recipient end") + " |",
        *(["| Representing sources | 005 Six categories of representative sources actually fall 12 It’s a different original example,54 Normal observation and assessment of items 366 Delete the signal check by source. | "
           +local("all_source_cards","Six card eligibility and scope")+" |"] if "all_source_cards" in verified else []),
        *(["| Source Retrieval and Discovery | 006 Two synthetic tenants, three-storey catalogues, and 18 A search request passes through a prior, standard answer, a review. | "
           +local("source_catalog","Source records and validation rates, full coverage")+" |"] if "source_catalog" in verified else []),
        *(["| Knowledge recovery | Same tenant, scope and object v1 Publication after withdrawal v2.007 After returning old backups twice in a row,v1 Withdrawn,v2 Still readable. | "
           +local("knowledge_restore","Return to independence")+" |"] if "knowledge_restore" in verified else []),
        *(["| Base Key Version | "+ " · ".join(local(k,t) for k,t in
              (("source_impact_006","006 Sources"),("knowledge_impact_007","007 Knowledge consumption"),("period_impact_008","008 Selective Query"),("release_impact_009","009 Change and Key-by-Key Source"),("report_impact_010","010 Key to statement 84"),("query_impact_011","011-Scheduled evidence 126 keys"),("origin_impact_012","012 Keys in original context 126"),("audit_012","012 Key-by-key independent recalculation"))
              if k in verified) +" | "+local("per_key","Original 1,008 keys")+" |"] if "source_impact_006" in verified else []),
        *(["| Deployment and recovery | 009 Physically tested at four simultaneous clients.24 Requests for permission and requests for permission 8 I’m not gonna ask you again P95 Both 15 milliseconds, time used to restore 0.172 Second, confirmed zero loss of version. | "
           +local("operations_009","Original timer, physical receipt and independent readback")+" |"] if "operations_009" in verified else []),
        *(["| Report Watermark | 010 Run! 30 Watermark, covering mirrors, exact snapshots and clearly incomplete.10 It’s not published after completion. Try again after recovery. Access 66 Entities received and completed 30 ♪ And then roll back ♪. | "
           +local("report_watermarks","Round by Round Standard Answers, Incoming and Roll Back")+ " |"] if "report_watermarks" in verified else []),
        *(["| Move installation path | New starter accepts visible dependency position.010 Read business pages in separate browsers in both modes and connect from the new process. Meetings, listening and PostgreSQL It’s all cleaned up."
           +("013 Normal shutdown of both modes to restore resource, exit code 0, Error flow to empty. Work processes, monitoring processes, and monitoring of the implementation of the PowerShell Return All 1." if "launcher_013" in verified else "Ctrl+C broadcasts 010 repeat stop on closed databases.")
           +" | "+" · ".join(local(k,t) for k,t in (("portable_010","010 Start and close original"),("launcher_013","013 Exit Retrometry"),("release_013","013 Document-by-document and baseline impact")) if k in verified)+" |"] if "portable_010" in verified else []),
        *(["| Command the host | 008 Let’s go Codex and Claude Two real ones CLI The requests reach local models in the network. After using the model chat template, both ends actually show a match to the previous target. | "
           +local("vendor_hosts","Protocol, output, token number and cost calibration")+" |"] if "vendor_hosts" in verified else []),
        "",
        "# Current schedule",
        "",
        "The original range of 304 old receipts has been reused." + str(state["counts"].get("ACCEPTED",0))
        + "Node. Current node with direct distribution condition is" + (",".join(state["ready"]) or "0")
        + ". Card receipt, applicable object and direct reliance" + local("dispatch","Current schedule snapshot") + ".",
        "",
        *[k + "(" + v["owner_words"] + ")" + v["scope"] + " "
          + local(k+"_subject","Signing and receiving objects") + " · " + local(k+"_review","Independent review") + " · "
          + local_path(ROOT/v["decision_source"]["path"],"Original person(s)") for k,v in adoptions.items()],
        *([ "", "# Scope of approved material to be completed", "", *material_rows,
            local_path(ROOT/"evidence/admission/central-confirmation-workbench.html","Pooled patches"), "" ] if material_groups else []),
        *(["When historical evidence is obtained, the six code paths should be opened by the original distribution package member and the original digest. The action test also retains the decommissioned repository, independent observation at the time of operation, and a byte bytes reconstruction before recovery." + local("old_code","Code Version Contrast")
            + (" · "+local("action_source","Operational test time line and source of reconstruction") if "action_source" in verified else ""), ""] if "old_code" in verified else []),
        "# F2 Residual integer confirm receipt",
        "",
        "| ADR | Current status | Direct Missing | Signing duties |","| --- | --- | --- | --- |",
        *["| "+k.removeprefix("WHOLE-")+" | "+v["state"]+" | "+(",".join(v["required"]) or "—")
          +" | "+v["role"]+" |" for k,v in sorted(summaries.items()) if k.startswith("WHOLE-A")],
        "",
        "# Material to be obtained #",
        "",
        "- Q06 Business error losses, non-efficiency and budget need to be recognized before projections are made and performed by two independent business evaluators and adjudication."
        "Next round 48 New questions have been kept independently, sealed, and the answers to the questions and procedures are kept separately." + local("pending_roles_and_thresholds","To be filled roles and thresholds"),
        "- T-AC02-N, T-AC11-P, T-AC11-N are still required to cover the original assertion and the specially constructed independent security opinion."
        + local("original_cases_and_adoption","Article by article of evidence"),
        *(["- SIGN-AC10 has been tested for original works, currently accepted as" + nodes["SIGN-AC10"]["state"] + "."
           + local("dispatch","Node-by-Node Status")] if "SIGN-AC10" not in adoptions else []),
        "- Platform-specific compatibility includes Fabric Warehouse/OneLake With hosting CI,SSRS Services,ChatGPT MCP Wait for the outside host. Access to approved synthetic data, examples and accounts that still need to be applied.",
        "- Q04/Q09 capacity, cost and waiting thresholds, as applicable, compatibility, independent adoption and stage of confirmation of receipt, according to the actual audience."
        + local("admission","Individual duties and scope") + " · " + local("matrix","F4 Completeness and remaining hard conditions")
        + ((" · "+local("gate_review_008","14 ADRs per item")) if "gate_review_008" in verified else ""),
    ]
    atomic(RUN/"execution-and-outstanding-gates.md",("\n".join(rows)+"\n").encode("utf8"))
    return result


if __name__=="__main__":
    print(write_summary()["node_states"])
