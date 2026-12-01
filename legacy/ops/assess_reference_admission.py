"""Prepare bound reference trial applications and re-read actual Q06 measurements."""
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import gzip
import json
from pathlib import Path
import re
import runpy
import sys
import zipfile

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
from reference_dispatch import encoded, fingerprint, content

ROOT = OPS.parent
BASE = ROOT / "baseline-revisions/CR-F2-004"
REV = ROOT / "evidence/reference-revision/20261130"
OUT = REV / "admission"
OLD = ROOT / "evidence/isolated-development/20261130"
HOLDS = ROOT / "evidence/W12-H01"
REVIEWER = "Codex /root/formalchange"
OWNER = ROOT / "evidence/admission/project-development/returns/20261130T054955Z/owner-message.txt"
QA = "Codex / root (independent review of the addressee; acceptance of the actual return record)"


def read(path):
    return json.loads(path.read_bytes())


@lru_cache(maxsize=None)
def ref(path):
    return dict(path=path.relative_to(ROOT).as_posix(), sha256=sha256(path.read_bytes()).hexdigest())


def write(path, body):
    path.parent.mkdir(exist_ok=True, parents=True)
    raw = encoded(body)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("Fixed output content changes to be recorded in a new cycle" + str(path))
    else:
        path.write_bytes(raw)
    return ref(path)


INTERFACES = {
    "IDENTITY": (["role_directory","source_http","actions"], ["tests/ui/decision_fixture.py","tests/sources/scoped_fixture.py"],
                 "The project leader has been allowed to test; IAM, security, data sources and export duties have not yet been submitted for joint approval of this identity and receiving-end configuration."),
    "SOURCE": (["source_http","source01","catalog","numeric"], ["tests/reference_revision/pilot-fixture.json","tests/sources/feed_fixture.py","tests/catalog/source_fixture.py"],
               "Synthetic sources, independent readbacks and reference indicators are available in original; field, QA, security and source management responsibilities have not been confirmed for this version and its open search threshold."),
    "MODEL": (["host","context","holdout"], ["tests/agent/receiver_fixture.py","tests/context/context_fixture.py"],
              "Offline model Actual test; this version of model tenure needs to be confirmed with the same object as licence applicability, platform/account function, business QA and information security."),
    "ACTION": (["actions","role_directory","case05"], ["tests/agent/workflow_fixture.py","tests/agent/receiver_fixture.py","tests/execution/broker_fixture.py"],
               "Local receiving end detectable; execution and approval of two separate duties and audit/QA shall confirm the boundaries of this operation with irreversible results, respectively."),
    "REPORT": (["report","shared_data_reports"], ["adapters/engineering/inputs.json","tests/engineering/reports.py"],
               "Reference generated/compiled, published and returned materials; the actual platform/source of the alleged interface, CI release and QA responsibilities have not yet been signed."),
    "KNOWLEDGE": (["knowledge","role_directory","conditional"], ["tests/knowledge/authority_fixture.py","tests/ui/knowledge_fixture.py"],
                  "Repossession kits are in place; the same subject ' s independent verification, approval, issuance of three posts and compliance/back-up responsibilities have not yet been identified."),
    "OPERATIONS": (["operations","release_restart","native_resolution"], ["ops/deploy/profiles.json","tests/deploy/review_recovery.py"],
                   "Restored/Volume sample;SRE, Security/KMS, Compliance, procurement and budget targeting and multi-facing domain evidence required to be approved on a case-by-case basis."),
    "EVALUATION": (["holdout","matrix","matrix_review"], ["tests/context/context_fixture.py","tests/benchmark/enterprise/dual_rating.py"],
                   "There is still a lack of prior recognition of the Q06 programme by two independent operational evaluators, adjudication, budget and QA/security responsibilities.")
}


def remeasure():
    code = ROOT / "tests/benchmark/enterprise/recheck_synthetic_evidence.py"
    review = runpy.run_path(str(code))["review"]
    panels = []
    for name, original in (("synthetic-20261130-001","synthetic-20261130-001"),
                           ("synthetic-20261130-002","synthetic-20261130-002"),
                           ("regression-20261130-001","synthetic-20261130-001")):
        folder, source = HOLDS / name, HOLDS / original
        result = review(folder, source)
        seal = read(source / "commitment.json")
        score = read(folder / "score.json")
        with gzip.open(folder / "predictions.jsonl.gz", "rt", encoding="utf8") as stream:
            outputs = [json.loads(line) for line in stream]
        before = read(source / "outputs-before-labels.json")
        assert before["commitment_sha256"] == ref(source / "commitment.json")["sha256"]
        assert before["predictions_sha256"] == ref(source / "predictions.jsonl.gz")["sha256"]
        assert seal["at"] < before["at"]
        if folder == source:
            assert before["at"] < score["scored"]
        assert all(r["input_tokens"] == r["observed_model_prompt_count"] for r in outputs)
        result.update(registered_limits=seal["criteria"], original_custodian=seal["custodian"],
                      independent_business_raters=seal["business_raters"],
                      met_local_margin={k:v["paired_95"][0] >= seal["criteria"]["lower_bound"]
                                        for k,v in result["result"].items() if k != "full"},
                      available_price_observations=sum(r["cost_minor_units"] is not None for r in outputs),
                      signed_formal_score=score["formal_score"],
                      scope="fresh holdout" if folder == source else "regression after original labels were opened",
                      artifacts=[ref(x) for x in [source/"commitment.json",source/"opened-labels.json",
                           source/"outputs-before-labels.json",folder/"predictions.jsonl.gz",folder/"receiver.jsonl.gz",
                           folder/"denials.jsonl.gz",folder/"measurement.json",folder/"score.json"]])
        panels.append(result)
    signoffs=read(HOLDS/"dual-rating-20261130-001/checks.json")
    return write(OUT/"q06-readback.json",dict(producer=REVIEWER,method=ref(code),panels=panels,
         technical_controls=signoffs["checks"],actual_business_rating_records=signoffs["actual_enterprise_ratings"],
         w06_local_candidate=ref(ROOT/"evidence/W06-T03/attempt-005/manifest.json"),
         independently_observed_w06=ref(ROOT/"evidence/W06-T03/independent-core-blind-004/review.json"),
         finding="The two sets of new real models left aside a total of 288 calls, with neither arm of the early panel reaching the original pre-registration of the local non-ineffective boundary; another set of new panels reaching the boundary. 144 re-opening the unresolved return is another. Prices are empty, two business scores and the originals of adjudication are not available.",
         status="INCONCLUSIVE"))


def observations(bindings, groups):
    return [ref(ROOT / relative) for relative in dict.fromkeys(
        f for group in groups for f in bindings["artifacts"][group]
        if f.endswith(".json") and "site_materials" != group)]


def prepare():
    build=REV/"reference-product-001/EAIEF-REF.zip"
    candidate=ref(build)
    assert candidate["sha256"] == read(build.with_name("build.json"))["candidate_sha256"]
    with zipfile.ZipFile(build) as z:
        assert z.testzip() is None
    manifest=read(BASE/"manifest.json")
    nodes={n["id"]:n for n in read(BASE/"dispatch/dag.json")["nodes"]}
    cards={n["id"]:n for n in read(BASE/"tasks/session_cards.json")["tasks"]}
    interfaces={i["gate_id"].removeprefix("I-"):i for i in read(BASE/"gates/scope_registry.json")["enterprise"]}
    bindings=read(OLD/"bindings.json")
    current=OUT/"session.json"
    if current.exists():
        session=read(current)
    else:
        now=datetime.now(timezone.utc)
        session=dict(prepared_at=now.isoformat(), expires_at=(now+timedelta(hours=8)).isoformat(),
                     window_origin="The operator limits this reference to eight hours within the approved project scope; the submission time is effective. Version, object, withdrawal or window change must be recalculated.",
                     ledger=read(REV/"dispatch/current.json")["ledger"])
    session_ref=write(current,session)
    ledger=json.loads(content(session["ledger"]))["nodes"]
    owner=ref(OWNER)
    revised=ref(REV/"governance/owner-direction.json")
    readback=remeasure()
    original=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
    benchmark=read(original)
    assert benchmark["source_class"]=="synthetic"
    with (ROOT/"evidence/baselines/members.tsv").open("r",encoding="utf-8-sig",newline="") as stream:
        archived=next(a for a in csv.DictReader(stream,delimiter="\t") if a["source"]=="F11/input_v1/benchmark/dataset.json")
    assert ref(original)["sha256"]==archived["sha256"]
    registered=read(OLD/"matrix/registration.json")
    assert registered["dataset"]==archived["sha256"]
    cases={t["id"]:t for t in benchmark["tasks"]}
    domains={}
    for lane,(groups,files,unresolved) in INTERFACES.items():
        domains[lane]=dict(source_fixtures=[ref(ROOT / f) for f in files], historical_observations=observations(bindings,groups),
                           remaining_role_or_scope=unresolved)
    data=write(OUT/"data-manifest.json",dict(origin="SYNTHETIC",public_datasets=[],archived_benchmark=archived,
       signed_member_index=ref(ROOT/"evidence/baselines/members.tsv"), archive_lock=ref(ROOT/"evidence/baselines/baseline-lock.json"),
       matrix_registration=ref(OLD/"matrix/registration.json"), native_snapshot_sha256=registered["source_snapshot"],
       gold_role="F1.1 Fixed certainty expectations can be counted only in readbacks; independent blind evaluation requires independent custody and genuine judgement before closure.",
       role="Local synthetic packagings, accompanying reference input for products and existing independent readback; program type packages are created by the listed version of the generator.",
       interface_inputs=domains, source_watermark=ref(ROOT/"tests/reference_revision/pilot-fixture.json")["sha256"]))
    archive=ROOT/"evidence/admission/confirmation-workbench.html"
    body=re.search(r'<script type="application/json" id="eaief-data">(.*?)</script>',archive.read_text("utf8"),re.S)
    packet=json.loads(body.group(1))["f4Preparation"]
    assert packet["registry_sha256"]==read(REV/"governance/owner-direction.json")["prior_registry"]["sha256"]
    selectors={n["node_id"]:n for n in packet["items"] if n["status"]!="ACCEPTED"}
    assert Counter(v["status"] for v in selectors.values())=={"AWAIT_AUTHORITY":44,"BLOCKED":1}
    authority=dict(owner_direction=owner,baseline_authorization=revised,granted_activity="Limit the local development, testing and correction of synthetic data; the responsible person has authorized the selection, generation, verification and archiving of materials.")
    common=dict(producer=REVIEWER,baseline=manifest["candidate_sha256"],environment="ISOLATED_REFERENCE",
                tenant="EAIEF-REF-CR004/local-synthetic",account="Codex reference runner / temporary local synthetic principals",
                candidate=candidate,data_origin="SYNTHETIC",dataset_manifest=data,
                adapter_build=ref(build.with_name("build.json")),observer=QA,
                observer_access="Independent read-only opens fixed expected, original reception records and source data, verified by SHA-256; results are distributed by object.",
                window={"from":session["prepared_at"],"until":session["expires_at"],"basis":session_ref},
                limits="External pay calls, business data, and no known sites are operational at all.",
                revoke="Stops the new call to this node, takes back the local synthesis authorization and terminates the subprocess; maintains the input digest, withdrawal time and submitted effects, and verifys the subsequent call and legacy in the independent readback.",
                authority=authority)
    roll={}
    def subject(key, operation, extra):
        body=dict(common,node=key,operations=[operation],criterion_sha256=fingerprint(nodes[key]),
                  required_role=nodes[key]["role"],upstream=nodes[key]["deps"],**extra)
        return write(OUT/"subjects"/(key+".json"),body)
    for lane,scope in interfaces.items():
        entry=f"ENTRY-I-{lane}"
        row=domains[lane]
        operation=scope["operations"]
        s=subject(entry,operation,dict(source_fixtures=row["source_fixtures"],previous_measurements=row["historical_observations"],
             source_watermark=fingerprint(row["source_fixtures"]),source_tenant="EAIEF-REF-CR004/local-synthetic/"+lane,
             oracle=dict(reference="gates/scope_registry.json#I-"+lane,sha256=fingerprint(scope)),
             source_control="Fixed reference input, independently read watermark and approved endpoints before and after recording; expired, revoked or object changes are suspended immediately."))
        for key in [entry,"TRIAL-I-"+lane,"QUAL-I-"+lane]:
            roll[key]=dict(application=s,criterion_sha256=fingerprint(nodes[key]),predecessors=nodes[key]["deps"],
                target_G=["NEW-"+a+"-G" for a in scope["adrs"]],target_I=[scope["gate_id"]],role=nodes[key]["role"],
                q=scope["Q"],state="NEEDS_SCOPED_ROLE_ATTESTATION" if key==entry else "WAIT_UPSTREAM",
                previous_measurements=row["historical_observations"],actual_local_activity="AUTHORIZED",
                gap=row["remaining_role_or_scope"] if key==entry else "Receipt should be obtained for the same object listed as a prefix.",
                evidence_scope="The original test follows only its specified version and operation; test admission, test, effect sign-off receipt.")
    for key,old in selectors.items():
        card=cards[old["card_id"]]
        c=card["id"]
        groups=bindings["cards"][c]["groups"]
        task=card.get("benchmark_shard",{}).get("task_id")
        sub=card.get("scope_requirements",{})
        flags=[]
        original_conditions=old["permit_offer"]["conditions"]
        for dep in ("W06-T03","W11-U04"):
            if any(dep in x for x in original_conditions):
                flags.append(dict(code="CANDIDATE_REVIEW",node=dep,reason="Target operation needs to be constructed for trial. Status is tied to ledger.",state=ledger[dep]["state"]))
        if task:
            assert task in cases
            flags.append(dict(code="SCORING_AND_BUDGET",reason="Discrepancies, offline models and call ceilings have been tied; task-by-mission independent business judgements, fault lines established before results are published, and cost budgets are still lacking."))
        if c in {"W12-T04","W12-F21","W12-F22","W12-H01"}:
            flags.append(dict(code="INDEPENDENT_GOLD",reason="Recalculates fixed, determinable key values and original call records; complete operations leave this object to be held independently, confirm expectations and apply ratings/ adjudication before forecasting."))
        if c=="W12-T11":
            flags.append(dict(code="CLOSURE",reason="160 carats and originals are fully reversible retroactively; independent conclusions on the various quality doors and dimensions of this version are still required."))
        for dep in nodes[key]["deps"]:
            if dep.startswith("ENTRY-"):
                flags.append(dict(code="TRIAL_PERMISSION",node=dep,reason=roll[dep]["gap"]))
        if c=="W12-A11":
            flags.append(dict(code="INDEPENDENT_SECURITY_RESULT",reason="This is only included in the normal delegation of authority process, audit and validation of existing independent assessments; formal findings of the approved independent security assessment for this version are required."))
        if c=="W12-F20":
            flags.append(dict(code="ALL_SIX",reason="The six scene-by-scenario independent observations must be organized on the same candidate; evidence of components with different constructions does not cover the full chain."))
        test_inputs=dict(benchmark={"source":archived["source"],"sha256":archived["sha256"],"selector":task or c},
            selected_groups=groups, previous_measurements=observations(bindings,groups),
            oracle={"card":"tasks/session_cards.json#"+c,"criterion":fingerprint(card),"acceptance":fingerprint(card["acceptance"])},
            source_watermark=registered["source_snapshot"], oracle_version=manifest["candidate_sha256"])
        if task:
            test_inputs["benchmark"].update(selector=task,task_sha256=fingerprint(cases[task]),variants=card["benchmark_shard"]["variants"],
                seeds=[42,43,44],trial_count=42,offline_model=registered["model"],limits=registered["budget"])
        if c in {"W12-T04","W12-F21","W12-F22","W12-H01"}:
            test_inputs["q06"]=readback
        # The application identifies controls by frozen IDs only for independent security result intake.
        operation="Validation of local normal authorization/audit review and independent controlled security assessment"+c+")" if c=="W12-A11" else sub["exact_operation"]
        application=subject(key,operation,test_inputs)
        related=[interface for interface,(used,_,_) in INTERFACES.items() if set(groups).intersection(used)]
        if task:
            related.extend(["MODEL","EVALUATION"])
        wanted=sorted(set(related))
        target_G=sorted({p for i in wanted for p in roll["ENTRY-I-"+i]["target_G"]})
        roll[key]=dict(application=application,role=nodes[key]["role"],criterion_sha256=fingerprint(nodes[key]),
            predecessors=nodes[key]["deps"],previous_status=old["status"],former_definition_sha256=old["definition_sha256"],
            target_card=c,target_G=target_G,target_I=["I-"+i for i in wanted],claimed_qualification_scope="Reference object/action used only for this time; permission or eligibility to start a test for each specific I must be verified by its own object.",
            ready_local_scope="You can immediately do a technical test and readback only with the above-listed input, the window and the approved isolated range.",
            formal_scope="This card is fully operated by the same object, official oracle and independent audit.",gaps=flags,
            state="WAIT_DEPENDENCIES" if any(f["code"] in {"CANDIDATE_REVIEW","TRIAL_PERMISSION"} for f in flags)
                  else "NEEDS_INDEPENDENT_GOLD" if flags else "READY_FOR_INDEPENDENT_REGISTRATION")
    qc=next(q for q in read(BASE/"gates/human_decisions.json")["decisions"] if q["id"]=="Q06")
    proposed=dict(benchmark="Isolated 6 local reference search tasks; 48 non-reusable new assignments, 8 by family, for independent standard answers Assessment, 3 original context arms.",
       gates={"hard_atom_retention":1.0,"forbidden_delivery":0,"local_candidate_token_saving":0.15,
              "candidate_paired_lower_bound":-0.05,"confidence":0.95,"family_resamples":10000},
       losses="Pre-test recognition of operational utility and loss weights in each field, most vulnerable layers of interruption caps, costs (including offline host accounting), budget ceilings and independent projections Sealed; local candidate thresholds listed above are inherited from established pre-registration and are only recommended for consideration at this time.",
       role_slots=["Independent field scorer A","Independent Area Ratinger B","dispute arbitrator","Operations, QA and security","budget authority"],
       proposed_status="AWAITING_INDEPENDENT_ROLE_AND_THRESHOLD_DECISIONS", earlier_results_visible=True)
    for key in ("Q06","W06-T03"):
        roll[key]=dict(state="INCONCLUSIVE",actual_recalculation=readback,criterion_sha256=fingerprint(qc if key=="Q06" else nodes[key]),
             predecessors=nodes["W06-T03"]["deps"] if key=="W06-T03" else [],target_G=qc["candidate_G_scopes"],target_I=qc["scope_ids"],
             scope=proposed,gap="Original confirmed receipt and area-by-section check. The collection has been shown to be returning only; Q06 needs an independent operational standard answer before the next set of projections, two reviewers score independently with the adjudication function, error cost and budget value.")
    for key in ["F3-SLICE","ENTRY-F3","RUN-F3","F3"]:
        n=nodes[key]
        roll[key]=dict(state="WAIT_DEPENDENCIES",criterion_sha256=fingerprint(n),role=n["role"],predecessors=n["deps"],target_I=["I-IDENTITY","I-SOURCE"],
          candidate=candidate,actual_local_activity="AUTHORIZED",previous_measurements=[ref(REV/"pilot-003/protocol.json"),
            ref(REV/"f3-independent-seal-001/gold.json"),ref(REV/"pilot-readback-002/readback.json")],
          gap="Pilot technical operation, stand-alone standard answers and returns can be reviewed item by item; formal approval of this node relies on the front of the same object.")
    for key,n in nodes.items():
        if key.startswith(("S-A","WHOLE-A")):
            roll[key]=dict(state=ledger[key]["state"],role=n["role"],criterion_sha256=fingerprint(n),predecessors=n["deps"],
                current_receipt=ledger[key].get("receipt"), scope=ledger[key].get("scope"),target_G=[n["scope_id"]] if n.get("scope_id") else [],
                target_I=sorted(i["gate_id"] for i in interfaces.values() if key.rsplit("-",1)[-1] in i["adrs"]),
                next_required=ledger[key].get("waiting_on",[]),identity="Original Records Only the subject of the original signature; all assigned PoC and independent duties must be completed for the entire signature.")
    result=dict(schema="eaief-cr004-scoped-gate-frontier-v1",producer=REVIEWER,baseline=manifest["candidate_sha256"],
       session=session_ref,ledger_as_of=session["ledger"],candidate=candidate,owner=owner,dataset_manifest=data,
       historical_catalog={"source":ref(archive),"registry":packet["registry_sha256"],"packet":packet["packet_sha256"],"originally_accepted_specific_objects":38,
           "originally_awaiting":44,"other_dependency_blocked":1},
       enrolled_by_this_preparation=0,counts=dict(Counter(v["state"] for v in roll.values())),rows=roll)
    answer=write(OUT/"reference-admission.json",result)
    print(json.dumps({"frontier":answer,"rows":len(roll),"counts":result["counts"]},ensure_ascii=False))


if __name__=="__main__":
    prepare()
