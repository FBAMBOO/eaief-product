"""Reconcile the eight open DAG nodes against registered local assets and candidate-specific receipts."""
from collections import Counter
import gzip
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
RESULT=BASE/"remediation-033/review/open-node-inventory.json"
ADM=ROOT/"evidence/reference-revision/20261130/admission"
IDS=("TRIAL-I-MODEL","TRIAL-I-EVALUATION","CHECK-P02","W08-T03","W11-T03","W12-B17","W12-A02","W12-A11")


def source_port():
    historical=BASE/"remediation-030/native"
    sealed=read(historical/"sealed.json")
    specification=read(checked(sealed["registration"]))
    source=read(checked(sealed["sources"]["AC02"]))
    assert source["registered"]==["1.0","2.0"]
    current=ref(BASE/"release-033/candidate/EAIEF-REF.zip")
    with ZipFile(checked(specification["candidate"])) as previous,ZipFile(checked(current)) as new:
        a=json.loads(previous.read("inventory.json"));b=json.loads(new.read("inventory.json"))
        groups=("adapters/source/","src/eaief/registry/","src/eaief/storage/","src/eaief/catalog/","src/eaief/policy/")
        names=sorted(k for k in set(a)|set(b) if k.startswith(groups))
        assert {"adapters/source/metadata_http.py","adapters/source/class_2/__init__.py","adapters/source/_source_port.py",
                "adapters/source/native_records.py","src/eaief/registry/__init__.py"}.issubset(names)
        for k in names:
            raw=previous.read(k)
            assert raw==new.read(k) and digest(raw)==a[k]==b[k]
        ports={k:b[k] for k in names}
    facts=[]
    methods=Counter()
    for link in sealed["rows"]:
        r=read(checked(link))
        if r["family"]!="AC02":
            continue
        wire=r["source_read"];fact=r["source_fact"];body=wire["body"]
        assert wire["http"]==200 and wire["headers"]["Cache-Control"]=="no-store" and body["request"]
        assert fact=={k:body[k] for k in ("version","scope","mode")}
        assert fact["version"] in source["registered"] and fact["scope"]=="S02" and fact["mode"]=="metadata_only"
        assert r["family_source"]==sealed["sources"]["AC02"]
        for op in r["target_calls"]:
            methods[op["method"]]+=1
            if op["method"]=="page":
                [asset]=op["result"]["refs"]
                assert asset==dict(type="source",tenant="site_east",id="calibration-register",revision=1,event="put")
        facts.append(dict(id=r["id"],cohort=r["cohort"],source_version=fact["version"],source_request=body["request"],
                          observations=[op["method"] for op in r["target_calls"]],original_outcome=r["response"]["status"],original=link))
    assert len({r["id"] for r in facts})==12 and len({r["source_request"] for r in facts})==12
    counts=dict(Counter(r["original_outcome"] for r in facts))
    assert counts=={"metadata_page":6,"pending_verification":5,"denied":1} and methods=={"live":19,"page":6}
    return dict(executed_candidate=specification["candidate"],compared_candidate=current,registration=sealed["registration"],
                execution=ref(historical/"sealed.json"),inputs=sealed["sources"]["AC02"],matched_package_members=ports,
                source_handshakes=12,requested_source_operations=dict(methods),original_outcomes=counts,rows=facts,
                reuse_scope="Versioned ordinary source metadata HTTP handshake and source page records only. Source code equality is checked on 033. The historical caller, model, scenario and product decisions remain attributed to their original 030 window.")


def verify():
    ledger_pin=read(RESULT)["dispatch_snapshot"] if RESULT.exists() else read(BASE/"dispatch/current.json")["ledger"]
    ledger=read(checked(ledger_pin))
    assert set(ledger["measured_open"])==set(IDS) and not ledger["ready"]
    dagpath=ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"
    graph={x["id"]:x for x in read(dagpath)["nodes"]}
    proofs={}
    def report(label,file):
        proofs[label]=ref(file)
        return read(checked(proofs[label]))
    hosts=report("local_named_clients",OUT/"named-hosts-025-024.json")
    assert set(hosts["clients"])=={"codex","claude"} and all(x["exact"] for x in hosts["clients"].values())
    platform=report("local_host_matrix",OUT/"platform-024-W11-T03.json")
    assert platform["nodes"]["W11-T03"]["status"]=="PARTIAL"
    ci=report("git_report_receipts",BASE/"remediation-025/report-ci/independent-review.json")
    assert ci["operations"]==dict(native_receiver_commits=66,changed_watermarks=30,rollback=30,unregistered_publish_effects=0)
    environment=report("w08_environment",BASE/"remediation-025/report-ci/environment.json")
    assert not environment["registered_services"] and environment["registered_fixture"]==ref(ADM/"w08-platform-004/fixture.json")
    fixtures={}
    for n in ("w08-platform-004","w11-host-004","vendor-clients-007","vendor-chat-008"):
        f=report(n,ADM/n/"fixture.json")
        if "environment" in f:
            assert f["environment"]=="ISOLATED_REFERENCE" and f["data_origin"]=="SYNTHETIC"
            fixtures[n]=dict(tenant=f["tenant"],operations=f["operations"],roles=f["source_role"])
        else:
            fixtures[n]=dict(endpoint=f["endpoint"],limits=f["limits"])
    assert "no cloud workspace" in fixtures["w08-platform-004"]["operations"][-1]
    profile=report("operational_recovery_profile",ADM/"operations-managed-session-009/run-profile.json")
    assert "local" in str(profile["role"]).lower() and "loopback" in str(profile["role"]).lower()
    fixture_note=report("owner_response",ROOT/"evidence/reference-revision/20261130/owner-return-1796049914366/result.json")
    response=read(checked(fixture_note["original"]))
    assert "ENTRY-I-EVALUATION" in response["items"]
    gate=report("originals_033",BASE/"remediation-033/review/overall-gate.json")
    assert gate["margin"]==-.05 and not gate["all_noninferior"]
    assert gate["regimes"]["fixed"]["noninferior"] and not gate["regimes"]["free"]["noninferior"]
    coverage=report("frozen_source_coverage",BASE/"remediation-031/diagnosis/source-coverage.json")
    assert len(coverage["coverage"])==3
    subscribers=report("ordinary_subscriber_033",BASE/"remediation-033/review/subscriber-ordinary.json")
    report("integrated_recovery_033",BASE/"remediation-033/review/subscriber-integration.json")
    overlap=report("component_overlap",BASE/"remediation-031/review/subscriber-cancellation-overlap.json")
    assert subscribers["native_denials"]==100 and subscribers["after_withdrawal_deliveries"]==0 and overlap["observed_overlap"]==20
    spec=report("specialist_scope",BASE/"remediation-025/specialist-inventory/comparison.json")
    evaluations=[json.loads(v) for v in gzip.decompress(checked(spec["reviewed_shard"]).read_bytes()).splitlines()]
    shard=[json.loads(v) for v in gzip.decompress(checked(spec["business_shard"]).read_bytes()).splitlines()]
    assert len(shard)==len(evaluations)==spec["distinct_keys"]==42 and all(v["native"] is None for v in shard)
    assert all(v["status"]=="not_run" and v["output_ref"] is None and v["score"]["business_end_to_end"] is None for v in evaluations)
    assert spec["current_specialist_keys"]==0 and spec["nodes"]["SYS-T-AC11-R"]=="PASS"
    for case in spec["historical_cases"].values():
        assert case["subject"]!=spec["candidate"]
        for item in case["sources"]: checked(item["file"])
    cases=report("ordinary_source_cases",BASE/"remediation-025/source-acceptance/run-001/independent-review.json")
    assert {k:cases["nodes"]["SYS-T-AC02-"+k] for k in ("P","N","R")}=={"P":"PASS","N":"PARTIAL","R":"PASS"}
    for raw in cases["sources"]: checked(raw)
    reused=source_port()
    reqs={k:graph[k]["detail"]["acceptance"] for k in IDS}
    rows={}
    def add(k,category,observed,remaining,local,external,evidence):
        reviewed=ledger["nodes"][k]["review"]
        assert read(checked(reviewed))["nodes"][k]["status"] in ("PARTIAL","FAIL")
        rows[k]=dict(dispatch_state=ledger["nodes"][k]["state"],snapshot_assessment=reviewed,original_acceptance=reqs[k],
                    condition=category,observed=observed,still_required=remaining,local_work=local,external_inputs=external,
                    supporting_reports=[proofs[n] for n in evidence])
    add("TRIAL-I-MODEL","partial_scope_and_external_receipts","Local SDK, genuine Codex and Claude clients and two native model budget studies have local receipts.",
        "Per-claimed managed host and provider-account observability, policy enforcement, model/usage evidence.",
        "Recalculate existing named-client and model observations for their frozen scope. Generic quality work remains possible.",
        "Reference provider account and managed ChatGPT MCP host bound to an allowed test operation, model, account scope and independent receiver.",
        ["local_named_clients","local_host_matrix","w11-host-004","vendor-chat-008"])
    add("TRIAL-I-EVALUATION","measured_failure","033 fixed/free full and baseline were each 43/72 and 38/72. Fixed passed; free lower confidence bound fell below -5 points.",
        "Noninferiority in both predeclared budgets and complete keyed evidence across required business operations.",
        "Further frozen-original regression, independent blind testing and generic remediation remain technically possible. Additional business source coverage is a separate evaluation.",
        "No external instance is needed for the isolated noninferiority experiment.",["originals_033","frozen_source_coverage","specialist_scope"])
    add("CHECK-P02","partial_controls_and_specialist_evidence","033 ordinary subscriber refusals 100/100 with zero new deliveries. Source/operation-specific timings, rollback and old receipts are available.",
        "Product-wide source, publish and egress enforcement plus attributable native decisions for all prescribed channels.",
        "Existing normal source and receiver records can be reconciled. Field coverage on other declared routes and eligible source contracts can still be assessed.",
        "Independent source/egress-owner records and qualified original specialist coverage for prescribed controls outside the exercised channels.",
        ["ordinary_subscriber_033","component_overlap","specialist_scope"])
    add("W08-T03","partial_scope_and_external_receipts","30 distinct local watermark changes, 30 rollbacks, 66 Git receiver commits; 033 receiver and sender recovery checked separately.",
        "Named Fabric/OneLake propagation, SSRS service subscription and hosted CI deploy/readback/rollback with same-watermark keys over the required rounds.",
        "Existing local artifacts and references can be reused for tested adapter and receiver scope.",
        "A bound isolated workspace, OneLake/Warehouse target, SSRS service, CI project, operator access and source/target receipts. Local installed clients have no such runtime receipts.",
        ["git_report_receipts","w08_environment","w08-platform-004","ordinary_subscriber_033","integrated_recovery_033"])
    add("W11-T03","partial_scope_and_external_receipts","Two locally installed named clients obtained their expected answers. Local receiver coverage is available for 12 mode/transport combinations.",
        "Every claimed host, account, tool, operation and policy epoch must be tested; treat unknown functions as unqualified.",
        "Previously registered CLI/SDK scopes can be rechecked. Empty managed-provider evidence cannot be derived from a loopback model quota.",
        "Managed ChatGPT MCP/other declared-provider session, account identity, supported operations, observable usage and receiver evidence for each.",
        ["local_named_clients","local_host_matrix","vendor-clients-007","vendor-chat-008","operational_recovery_profile"])
    add("W12-B17","missing_keyed_native","42 model keys exist in each original budget; all 42 native business results are absent in the frozen shard.",
        "Original specialist-native request, result and source outcome attached to each task/variant/seed, including failures.",
        "This audit re-read the two original 42-row shards; a model response or a generic permission receipt cannot supply a missing business result.",
        "Independently produced, same-key original specialist run material with the tested product identity.",["specialist_scope"])
    add("W12-A02","partial_original_cases","024 P and R are independently accepted for that build; N remains partial. 12 later versioned 030 metadata handshakes were re-opened and its isolated source adapter code compared to 033.",
        "Remaining original N conditions, including the original source decision and corroborating I/O inventory.",
        "030 metadata HTTP version/scope/mode and six native page receipts can be reused under their explicitly matched source-port scope; no 033 execution is inferred.",
        "Candidate-bound independent original N evidence for the specialist portion outside the ordinary recorded cases.",["ordinary_source_cases"])
    add("W12-A11","partial_original_cases","024 ordinary R has an equivalence receipt; earlier specialist P/N materials identify another product. The original three-case set remains incomplete.",
        "Original P and N conditions with complete, candidate-bound policy, source and egress/DB records, and all three cases bound at acceptance.",
        "Previously received ordinary evidence can be reviewed or narrowed by route; the original keyed specialist material is still missing.",
        "Qualified original specialist P/N traces and source-owner corroboration that correspond to the candidate.",["specialist_scope","ordinary_subscriber_033"])
    return immutable(RESULT,dict(program=ref(Path(__file__).resolve()),dispatch_snapshot=ledger_pin,baseline_dag=ref(dagpath),
        formal_candidate=ledger["reference_candidate"],compared_candidate=gate["candidate"],ready_at_snapshot=ledger["ready"],nodes=rows,
        local_reference_assets=fixtures,linked_reports=proofs,ordinary_source_reuse=reused,
        registered_original_model_gate={k:dict(scores=v["arm_scores"],lower=v["paired_ci95"][0],passed=v["noninferior"]) for k,v in gate["regimes"].items()},
        boundary="Snapshot of registered local assets and observed open DAG nodes. It cannot establish exhaustion of further local development, experiments or remediation. Technical comparison and historical scope reuse do not certify a full node or authorize a site launch."))


if __name__=="__main__":
    print(verify())
