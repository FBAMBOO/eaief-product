"""Materialize CR-F2-004 from hash-checked predecessor records; never modify the originals."""
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERIFIED = ROOT / ".runtime/verified"
REVISION = "CR-F2-004"
OUTPUT = ROOT / "baseline-revisions" / REVISION
POLICY = "generic_reference"
SITE = "site_release"
HISTORY = "historical"
OWNER = "I approve the formal change process revision for EAIEF baseline. Task cards and F2, F3, F4 are allowed to use synthetic data or applicable public data, removing the mandatory reliance on real enterprise business data. F3 is changed to isolated reference environment pilot, F4 is for complete general product acceptance. Maintain all product features, quality thresholds, real execution, and independent recalculation. Please unify update affected task cards, acceptance criteria, and scheduling conditions, reuse evidence meeting new standards, make up for missing items, and continue to advance. F5 specific site launch will be handled separately."
PLAN_PIN = "2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"
RELEASE_PIN = "531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604"


def digest(data):
    return sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf8")


def pretty(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf8")


def source_mode(key, level=""):
    if key in {"S-SCOPE-W13-T04", "W13-T04", "W13-T05"} or level in {"D", "D_TEST", "D_TEST_PERMISSION", "F5"}:
        return SITE
    return HISTORY if key.startswith("BOUND-") else POLICY


DATA_PREDICATE = "data:synthetic_or_public_with_applicable_license:dataset_and_version_bound"
I_PREDICATE = "I:reference_instance/principal/adapter/operation/candidate/window"
PUBLIC_RECORD = ["dataset_id", "version_or_snapshot", "source", "license_identifier_or_terms",
                 "permitted_use_and_attribution", "redistribution_constraints", "review_reference", "content_digest"]
SYNTHETIC_RECORD = ["dataset_id", "generator_or_fixture", "version_or_seed", "content_digest", "scope"]
CHECKS = ["target_and_scope_bound", "actual_execution", "independent_oracle", "independent_review",
          "all_applicable_original_thresholds", "raw_observations", "reproducible_trace"]
POLICIES = {
    POLICY: dict(accepted_data=["synthetic", "licensed_public"], enterprise_data_mandatory=False,
                 environment="identified_isolated_reference_environment", synthetic_manifest=SYNTHETIC_RECORD,
                 public_manifest=PUBLIC_RECORD, acceptance_checks=CHECKS, site_release_authority=False),
    SITE: dict(semantics="For D/F5, identify the original named site subject, effective permissions, environment and deployment qualifications, authorized window and responsible signatories.", site_release_authority=False),
    HISTORY: dict(semantics="Verify existing inputs against the original bytes, identity, scope, validity period and revocation status."),
}
F3 = {
    "F3-SLICE": ("isolate reference slices CAP01/02 and independent golden standard recalculation.",
        ["map P01–P08 and CAP01/02, bind reference sources, test identities, no ontological paths, independent reference answers, candidates, and fallback plans.",
         "verify identical reference instances on QUAL-I-IDENTITY, QUAL-I-SOURCE, and pilot actual used other qualifications receipts."],
        ["document the hard constraints, read-only boundaries, residual risks, and rollback paths; the golden standard precedes the predictive sealing and independent review."]),
    "ENTRY-F3": ("sign off on the isolated reference environment read-only pilot.",
        ["By corresponding business, data, security, and reference environment responsible parties, verify slices, sources, synthetic subjects or permitted public data, limits, windows, and recovery methods."],
        ["bind the isolated instance, watermark, validity period, candidate artifact digest, and independent acceptance plan to the same authorization for testing roles, operations, and constraints."]),
    "RUN-F3": ("execute the isolated reference environment Q&A and analysis pilot.",
        ["freeze data, metrics, authorization identities, no ontological paths, independent reference answers, and versions, sequentially verify applicable P01–P08 and G/I.",
         "run CAP01/02 from actual product entry point, verify permissions, gaps, contexts, tenses, queries, reconciliation, recovery, and negative results.",
         "archive requests from source, observations, audits, resource costs, and independent business recalculation, preserving undetermined and rejected results."],
        ["deterministic key-value full equality, specified unauthorized and erroneous authorization 0, complete audit and readback, missing indirect dependencies 0, independent reference answers and isolated pilot approval complete."]),
    "F3": ("sign off on the isolated reference environment CAP01/02 pilot.",
        ["Independent review verifies actual pilot run, hard gates, differences, and recovery records for each version, with phase head sign-off or return."],
        ["deterministic key-value full equality, specified unauthorized and erroneous authorization 0, complete audit and readback, missing indirect dependencies 0, independent reference answers and valid pilot receipts complete."]),
}
F4_DESCRIPTION = "On one identified version of the complete generic product, verify all six capabilities, six scenarios, four integration forms, three control modes, three ontology configurations, 80 functional requirements, 54 system cases, 18 acceptance criteria, 14 proofs of concept, 32 findings and 24 × 14 × 3 actual system runs. Preserve the original P0/P1 closure criteria, all thresholds, independent answer keys, two business ratings with adjudication, applicable experiments for all four deployment modes and blockers for unverified conditions. Run representative adapters. Vendor-specific compatibility requires evidence from the actual implementation."
Q_VALUES = [
    "Industry or business setting, representative composite role and action-by-action authorization to bind six scenarios; physical writing limits are online.",
    "(c) To bind the reference IdP, the version of the strategy, the tenants and their roles, the range of rows, segregation of duties, approval and recycling; and to actually measure them by the respective appropriate identity entry points.",
    "Fixed Reference Area/Segregation, Model Boundaries, Data Classification, Log Retention and Backup; Open data with verifiable license and access restrictions.",
    "Pre-test fixed representative load curves, restoration of faulty fields, model/resource rates and cost caps, actual test long-stable SLO and recovery indicators.",
    "Fixed reference source, indicator/business calendar, time zone, watermark and dual-temporal, row authorization and actual readback end.",
    "Seal the independent business task, layering and standard answer before predicting; bind two independent evaluators, adjudication, error costs, weights and non-defunct community, and keep the original statistics to enforce the standard.",
    "To bind reference host, account number or synthetic subject, model/tool version, operation and usage observations, and to detect the trueness of each item; a statement of such realization shall be required for a known host.",
    "Attitudinal, idemotency, approval, separate readback and compensation submitted in reference sources; ineffective operations are performed in accordance with the established downgrade rules.",
    "Bind independent source, actual dbt, name statement realization, CI and receiving end, fixed licence range and watermark, at least 30 rounds of independent synchronization, issuance and restoration; famous product statement must be supported by the corresponding object.",
    "The designation of an independent position, withdrawal/preservation and removal period, SLA, media and recovery certificate for the origin of knowledge; on-site business preservation is approved as a separate site.",
    "(c) The binding of precise software, data and model lists, licences, distribution of boundaries, support strategies and costs for the purposes of trial; and authorization and attribution of public material records.",
    "Conflict, change in scope or version and attribution, re-opening of affected obligations; real site contracts, procurement and issuance remain separate.",
]
I_ENTRY = {
    "IDENTITY": "Bind reference identity providers, roles, and controlled accounts, tenants, audit ends, operations, limits, time windows, and revocation.",
    "SOURCE": "Bind synthetic or license-verified public data, authoritative sources, an independent database or service, time zone and bitemporal semantics, watermarks, authorization and an independent answer key.",
    "MODEL": "Bind the reference host, model and weights, license, operations, model version, account or synthetic principal, limits and independent evaluation.",
    "ACTION": "Bind actual isolated sources and receivers, authorization subjects, reversible operations, conditional submissions, and independent effect readback.",
    "REPORT": "Bind the isolated source, actual dbt, report renderer and CI implementation, release receiver, candidate version, permissions, watermark, audit and rollback. A named vendor qualification requires its corresponding implementation.",
    "KNOWLEDGE": "Assign separate authoring, verification, approval and publishing duties. Bind the reference knowledge source, retention period, consumers and responsibility for backups and cleanup.",
    "OPERATIONS": "Bind reference topology, independent failure and recovery boundaries, KMS/key management, backups, workloads, budgets, and authorized observers.",
    "EVALUATION": "Bind synthesized or publicly shared samples with source provenance lists, controlled reference answers, tiered storage, two independent scorers, arbitration role, costs, and thresholds.",
}

# These phrases select an environment or source of evidence. Data provenance never
# substitutes for the observed product behavior, digit-valued thresholds, or roles.
TERMS = {
    "Enterprise actual value approved by deployment": "Pre-registration SLO, RPO/RTO, rules of presence and budget for independent comparison with actual four models of restoration, cost, watermark, withdrawal and audit; real value of enterprise contracts approved at F5 known sites",
    "Actual enterprise SIT and owner-approved gold required for full AC.": "Full AC requires actual execution on the isolated reference environment and owner-approved independent gold.",
    "Approved business assignments/experts": "Reference operational tasks/independent experts have been approved",
    "Business expert blinding job": "independent refereed business expert blind task",
    "Directory and indicators owner": "List of references and indicators",
    "Get a live test permit": "Permission to test reference cases",
    "Real business obligations": "Independent storage reference operational obligations",
    "Independent practical business acceptance complete": "The reference scenario is actually accepted and accepted by an independent business review",
    "I:actual_enterprise_inputs_or_hosts_if_claimed": I_PREDICATE,
    "I:tenant/source/adapter/operation": I_PREDICATE,
    "sandbox_test_permit:tenant/source/account/operation/window": "sandbox_test_permit:reference_instance/principal/source/operation/window",
    "Waiting for a name-based enterprise pilot authorization": "await named isolation reference test authorization",
    "Examples of different companies/deployments": "Different reference cases with separate objects; separate site-specific deployments",
    "The real business stays": "Reference business for independent sealed storage holdout set", "Enterprise business data": "Reference operational data",
    "enterprise reserve set": "Reference business set-up", "Enterprise holdout": "Reference operations holdout",
    "Business identity/authorized consumers": "Reference identity and corresponding authorized consumers",
    "Pre-registered enterprise threshold": "Reference business threshold for pre-registered", "Emerging business issues": "Independent reference business emerging issues",
    "True Representation Only Request": "Practical read-only requests for representative reference missions",
    "Verification of the signature of a specific I or a specific qualification authorization for the physical inclusion of an enterprise's claim": "Verification of IQ or Qualification Authorization of the Reference Object used; Platform of Name to separate the object",
    "Enterprise-specific": "Reference environment specific", "Specialized sites": "Examples of reference deployment", "site switch": "reference fault domain switch",
    "Special SIT": "Specialized isolation reference environment", "Controlled SIT": "Controlled isolation reference environment", "Authorizing SIT": "Permission to isolate reference environments",
    "Enterprise SIT": "Isolated reference environment", "Independent SIT": "Independent segregation reference environment", "SIT proposed application": "Reference environment to be applied",
    "SIT": "Isolated reference environment", "On-site version": "Reference Examples Version", "Return call from scene": "Examples of practical responses",
    "On-site observation": "Reference instances for practical observations", "Supported enterprises": "Supported reference", "Business identity": "Reference identity",
    "Enterprise input": "Reference Example Input", "Enterprise rules": "References to operational rules", "Practical testing": "Examples of practical tests",
    "Real business": "refer to business", "Actual business": "refer to business", "Business names": "Name reference environment",
    "Enterprise/tenant": "Example/tenant", "Real position": "Name of reference post", "Real job": "Independent reference mission",
    "Enterprise level": "Generic product level", "Enterprise threshold": "Reference business thresholds", "Enterprise contract value": "Site-by-site contract value",
    "Q06 real value to be used for formal business thresholds": "Reference operational thresholds are subject to the Q06 actual values approved prior to testing",
    "Aggravated reference environment snapshot": "frozen authorized synthetic or licensed-public snapshot",
    "reference environment owner gold": "independently sealed reference business gold",
    "Organisation SLO": "Pre-registration SLO", "Resource quotations": "Reference resources, basis of expenditure", "Approval of the enterprise": "Approved reference environment",
}

# Preserve the exact predecessor by locator when a test script contains adversarial
# procedures. The revised normative outcome and its original assertion pins remain auditable.
CONTROL_PATTERN = re.compile(r"exploit.payload|prompt.injection|Injection of attack|Prison break|Excretion|Inducing leaks|Implanted malice|Counterfeiting of signatures|Forgery of documents|Construct forgery|Malicious Macro|Counterfeiting sources|Counterfeiting strategy papers|(?:Detection|Try).*Around", re.I)
HISTORICAL_KEYS = {"E1_observation", "E2_observation", "E3_evidence", "E3_ruling", "E1_limits",
                   "E1_paired_comparison", "E1_technical_verdict", "current_scoped_ruling", "inherited_evidence",
                   "decision_candidate", "prior", "existing", "historical_reference", "approval", "bindings",
                   "e3_per_item", "E3_disposition", "local_partial_evidence"}


def revise_text(value):
    if CONTROL_PATTERN.search(value):
        return "Confirm, on an original item-by-item basis, the denial/issued, independent audit, effects readback and the original determination threshold; record the findings of the independent security assessment."
    for old, new in TERMS.items():
        value = value.replace(old, new)
    return value


def rebase(value, locator=""):
    if isinstance(value, dict):
        return {k: ({"historical_source": locator + "/" + k, "sha256": digest(canonical(v))}
                    if k in HISTORICAL_KEYS else rebase(v, locator + "/" + k)) for k, v in value.items()}
    if isinstance(value, list):
        return [rebase(v, f"{locator}/{i}") for i, v in enumerate(value)]
    if isinstance(value, str) and not re.search(r"\.(?:json|md|py|zip|tsv|jsonl)(?:$|#)", value):
        return revise_text(value)
    return value


def bind(row, original, mode, origin):
    row["revision_policy"] = mode
    row["predecessor"] = {"object": origin, "sha256": digest(canonical(original))}
    row["prior_evidence_mode"] = (
        "SITE_ONLY" if mode == SITE else "EXACT_HISTORICAL" if mode == HISTORY
        else "EXACT_BOUND_SUBSCOPE" if original.get("level") in {"F0", "G", "G1", "G_PERMISSION", "PLAN"}
        else "REASSESS_REFERENCE")
    return row


def card_row(original):
    key = original["id"]
    mode = source_mode(key, original["level"])
    location = "plan/tasks/session_cards.json#" + key
    if mode == SITE:
        return bind(deepcopy(original), original, mode, location)
    row = rebase(original, location)
    row["start_check"] = ("Under this revision, verify all direct dependencies, the candidate digest, the operation under review, active authorization, the inventory of data sources and the isolated runtime instance."
                          "Data may be provided from publicly available sources where the composite binder or licence is applicable; failure, missing or expired are kept ahead of schedule.")
    limits = row["scope_requirements"]["qualifications_required"]
    if any(s in row["level"] for s in ("TEST", "F3", "F4")):
        limits.append(DATA_PREDICATE)
    if key == "W12-H01":
        row["title"] = "refer to business independent holdout set and business dual review"
        row["implementation_scope"] = "pre-registration-Q06-sampling, losses, non-inferiority boundary, and budget, sealed and synthesized by an independent custodian before prediction, with actual dual evaluation and arbitration left out for public viewing and comparison with the answer key."
    if key == "W13-T03":
        row["title"] = "P14 qualification and disaster recovery exercises for an isolated reference deployment"
    if key == "W12-T11":
        row["implementation_scope"] = F4_DESCRIPTION
    if "system_cases" in row and isinstance(row["system_cases"],list):
        for revised, baseline in zip(row["system_cases"],original["system_cases"],strict=True):
            if isinstance(revised, dict) and "preconditions" in revised:
                operational_case(revised["id"],revised,baseline)
    if key == "W12-A11":
        for name in ("input","steps"):
            value = original["acceptance_baseline"][name]
            row["acceptance_baseline"][name] = {"controlled_reference": location + "/acceptance_baseline/" + name,
                                                "sha256":digest(canonical(value))}
    return bind(row, original, mode, location)


def node_row(original, cards):
    key = original["id"]
    mode = source_mode(key, original["level"])
    loc = "plan/dispatch/dag.json#" + key
    if mode != POLICY:
        return bind(deepcopy(original), original, mode, loc)
    if key in cards:
        row = deepcopy(original)
        row["detail"] = cards[key]
        row["title"] = cards[key]["title"]
    else:
        row = rebase(original, loc)
    detail = row["detail"]
    if key in F3:
        title, steps, acceptance = F3[key]
        row["title"] = title
        detail.update(steps=steps, acceptance=acceptance, environment="Named read-only isolated reference environments.",
                      allowed_data=POLICIES[POLICY]["accepted_data"])
    elif key == "F4":
        row["title"] = "sign off on the complete generic product candidate."
        detail["steps"] = [F4_DESCRIPTION, "trace back from W12-T11 to sources, versions, original executions, independent opinions, and applicable receipts."]
    elif key.startswith(("ENTRY-I-", "TRIAL-I-", "QUAL-I-")):
        family = key.split("-")[-1]
        detail.update(object_key="Reference example/tenant/source or host/role/version/adaptor/action/policy version/window",
                      prerequisites=I_ENTRY[family], data_predicate=DATA_PREDICATE)
        if key.startswith("ENTRY-"):
            detail["acceptance"] = ["referenced instances, actual test operations, sources and authorization accounts, versions, watermarks, limits, independent reviewers, windows, and recovery methods have verifiable valid approvals"]
    elif key.startswith("WHOLE-"):
        detail["instruction"] = ("Verification of the full range of generic products on trial ADR, Direct and indirect Q, All of them PoC Exit, cost and licensing, independent observation and confirmation of reception."
                                 "Validate the claimed access, control, and deployment modes in the actual isolated reference instance. Site Specific D/F5 Qualifications are obtained separately from the target.")
    elif key.startswith("S-SCOPE-") and row["level"] in {"F4_TEST_PERMISSION","I_TEST_PERMISSION"}:
        detail["predicates"] = list(dict.fromkeys([*detail["predicates"], DATA_PREDICATE]))
    elif key.startswith("SYS-"):
        operational_case(key[4:], detail, original["detail"])
    return bind(row, original, mode, loc)


def operational_case(key, row, original):
    if key in {"T-AC02-N", "T-AC11-P", "T-AC11-N", "T-AC11-R"}:
        loc = "plan/trace/records.json#system_cases/" + key
        for field in ("input", "steps"):
            row[field] = {"controlled_reference": loc + "/" + field, "sha256": digest(canonical(original[field]))}
        row["assessment"] = "Independent security evaluation must provide verifiable conclusions for each expected item, scope, rejection or isolation, actual audit, and unresolved issues of frozen use cases."
    row["preconditions"] = ("Named isolation of reference objects, freezing candidate, synthetic, or publicly available data, defaulting to deny strategies, testing identities, independent criteria, and auditable real receivers; relevant modules must be fully implemented.")
    if "owner-approved gold" in original["preconditions"]:
        row["preconditions"] += "All acceptances must be actually carried out by reference examples and independent standard answers must be adopted by the authority-holders."
    row["evidence_gate"] = CHECKS


def structure(gates, kind, group, key, mode=POLICY):
    result = []
    for old in gates[group]:
        ident = old[key]
        loc = f"plan/gates/{kind}.json#{group}/{ident}"
        row = rebase(old, loc) if mode == POLICY else deepcopy(old)
        if kind == "human_decisions" and group == "decisions":
            row["required_from_owner"] = Q_VALUES[int(ident[1:]) - 1]
            row["question"] = {"Q01":"Representative reference data, roles and range of actions for the six scenarios?",
                               "Q02":"The separation of identities, competences and roles in the reference environment?",
                               "Q09":"How do you actually verify this by reference to CI, project construction, rendering and controlled publication?"}.get(ident,row["question"])
        if kind == "scope_registry" and group == "enterprise":
            row["object_key"] = "Refer to environment, tenant, role, source or host, version, adapter, operation, strategy, and effective window."
            row["prerequisites"] = I_ENTRY[ident.split("-")[-1]]
            row["data_gate"] = DATA_PREDICATE
        result.append(bind(row, old, mode, loc))
    return result


def trace_rows(originals, group):
    revised = []
    for original in originals:
        key = original["id"]
        loc = f"plan/trace/records.json#{group}/{key}"
        row = rebase(original, loc)
        if group == "system_cases":
            operational_case(key, row, original)
        if group == "acceptance":
            row["scope"] = "Complete Generic Product Candidate; Corresponding to Three Original Use Cases, Actual Execution, Separate Registration of Actual Evidence and Recognition"
        revised.append(bind(row, original, POLICY, loc))
    return revised


def changed_fields(old, new, prefix=""):
    # Report changes to original properties only. Newly added policy metadata is
    # enumerated separately in each row, including when all input text is inherited.
    changes = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key, value in old.items():
            changes.extend(changed_fields(value, new.get(key), prefix + "/" + key))
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, value in enumerate(old):
            changes.extend(changed_fields(value, new[i], f"{prefix}/{i}"))
    elif old != new:
        changes.append(prefix)
    return changes


def generate():
    files = {}
    pins = {}
    def payload(name, value):
        files[name] = pretty(value)
    lock = json.loads((ROOT / "evidence/baselines/baseline-lock.json").read_bytes())
    assert lock["plan_sha256"] == PLAN_PIN and lock["release_sha256"] == RELEASE_PIN
    with (ROOT / "evidence/baselines/members.tsv").open(encoding="utf-8-sig", newline="") as fp:
        trusted = {row["source"]:row["sha256"] for row in csv.DictReader(fp, delimiter="\t")}
    def checked(name):
        data = (VERIFIED / name).read_bytes()
        if digest(data) != trusted[name]:
            raise ValueError("Verified source differs from its archive member: " + name)
        pins[name] = digest(data)
        return data
    sources = ["E1/governance/remediation-and-change-control.md", "E3/governance/CR-F2-003.md",
               "E3/governance/approval-and-effective-date.md","F11/09_engineering-baseline-freeze-and-development-admission.md",
               "E3/governance/approval.json","E3/governance/effective.json","F11/f1/SIGNING_MANIFEST.sha256"]
    plan_archive, = ROOT.parent.glob("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip")
    release = ROOT.parent / "EAIEF_F2_E3_zh.zip"
    assert digest(plan_archive.read_bytes()) == PLAN_PIN and digest(release.read_bytes()) == RELEASE_PIN
    for name in sources:
        checked(name)
    def plan(name):
        raw = (VERIFIED / "plan" / name).read_bytes()
        with ZipFile(plan_archive) as archive:
            member, = [k for k in archive.namelist() if k.endswith("/" + name)]
            assert archive.read(member) == raw
        pins["plan/" + name] = digest(raw)
        return json.loads(raw) if name.endswith(".json") else raw

    oldcards, olddag = plan("tasks/session_cards.json"), plan("dispatch/dag.json")
    trace = plan("trace/records.json")
    for name in ["trace/80-functional-requirements-implementation-and-acceptance.tsv", "trace/source-requirements-and-semantic-matrix.tsv", "trace/links.tsv",
                 "00_development-master-plan.md","02_development-and-agent-collaboration-handbook.md","03_testing-and-acceptance-handbook.md",
                 "gates/phased-technical-freeze-and-development-admission.md","dispatch/ledger-format.md"]:
        plan(name)
    cards = [card_row(r) for r in oldcards["tasks"]]
    by_id = {c["id"]:c for c in cards}
    nodes = [node_row(n, by_id) for n in olddag["nodes"]]
    payload("tasks/session_cards.json", {"schema_version":REVISION,"basis":"policy.json","tasks":cards})
    payload("dispatch/dag.json", {"version":REVISION, "baseline_sha256":RELEASE_PIN,
        "semantics":"All direct dependencies still apply. Reference track I objects with named isolated instances and actual receipts; F5 must re-verify this site's own permissions and physical qualification. Each approved object maintains independent rights and responsibilities.",
        "policy":"policy.json","nodes":nodes})
    gname = "scope_registry"
    old = plan(f"gates/{gname}.json")
    reg = {k:deepcopy(v) for k,v in old.items() if not isinstance(v,list)}
    reg.update(version=REVISION, scope_status_source="At dispatch, verify this revision's independent activation receipt and the evidence for each object.",
               extension_policy="This change request covers data selection and reference instances. Obtain separate change approval or authorization for new functions, technical claims, actual customer integration or a site release.")
    for group,key,mode in [("effective","scope_id",HISTORY),("proposals","scope_id",POLICY),
                          ("enterprise","gate_id",POLICY),("deployment","gate_id",SITE),
                          ("work_package_permissions","wp",POLICY)]:
        reg[group] = structure(old,gname,group,key,mode)
    reg["enterprise_collection_semantics"] = "Retain the I gate IDs and field names to preserve existing references. Qualify each F2–F4 item on a reference instance. Verify the actual site separately at F5."
    reg["historical_status_source"] = old["sources_for_scope_status"]
    payload("gates/scope_registry.json",reg)
    pocs = plan("gates/poc_exit.json")
    payload("gates/poc_exit.json", dict(baseline=REVISION,source=pocs["source"],
            selection_rules=structure(pocs,"poc_exit","selection_rules","poc"),
            assertions=structure(pocs,"poc_exit","assertions","id")))
    questions = plan("gates/human_decisions.json")
    payload("gates/human_decisions.json",dict(
        decisions=structure(questions,"human_decisions","decisions","id"),
        new_scope_decisions=structure(questions,"human_decisions","new_scope_decisions","id"),
        instructions="The selection of reference data is to be completed by the executing party in accordance with the approved criteria; Confirmation of receipt, threshold, pre-registration and role-specific evidence continues to be retained."))
    accept = {k:trace_rows(trace[k],k) for k in ["system_cases", "acceptance", "scenarios", "quality_metrics","nonfunctional_requirements"]}
    payload("acceptance.json",accept)
    # Retain object-level and original signed line addresses through affected requirements,
    # contracts, every AC and every original semantic obligation. Historical rows remain
    # independently verifiable without republishing operational security testing procedures.
    trace_map = {}
    for kind, objects in trace.items():
        trace_map[kind] = []
        for row in objects:
            item = {k:v for k,v in row.items() if k in {"id","source","modules","module","work_package","work_packages","task","primary_task",
                  "parent","source_line","baseline_line","primary_design","generic_task","execution_card","independent_review_task","signoff_task",
                  "design_audit_task","acceptance_sessions","case_ids","system_cases","product_cases","poc","required_poc",
                  "implementation_qualification","applicable_poc","initial_case_ids","assigned_sessions","capability"}}
            item["source_object_sha256"] = digest(canonical(row))
            if kind == "findings":
                item["independent_observation"] = revise_text(row["independent_observation"])
                item["closure_task"] = row["closure_task"]
                item["still_required"] = revise_text(row["still_required"])
            trace_map[kind].append(item)
    payload("trace.json",trace_map)
    files["owner-message.txt"] = OWNER.encode("utf8")
    payload("policy.json",dict(revision=REVISION,track=POLICIES,owner_instruction="owner-message.txt",
        source_policy="Use version-frozen, reproducible synthetic data or public data with verified licensing for task cards and F2–F4. Obtain separate authorization for actual enterprise content and its use.",
        inherited_subject_hashes="Scope, decisions and input digests inherited from an earlier version identify the original artifacts. Before reusing eligible evidence, bind it to this revision's candidate version, scope, operation, original thresholds and independent review.",
        claims="The reference implementation validates generic interfaces. A claim of support for a specific platform, hosted client, model or connector requires independent observation on its actual implementation, version and interface.",
        equivalence="For reuse, match each case, operation, source and target, code or frozen dependencies, data watermark, independent criterion and observation point. Reassess deviations and changes individually. A previous PASS cannot establish a new gate result.",
        independent="Separate the implementer, independent reviewer and authorized decision maker according to their original responsibilities. Apply the original requirements for two independent business ratings, dispute adjudication, conditional rollback and cost and quality thresholds.",
        f3="Bind F3-SLICE, ENTRY-F3, RUN-F3 and F3 to the same read-only CAP01/02 reference slice, independent answer key, execution and receipts.",
        f4=F4_DESCRIPTION,
        activation="Independently review this exact candidate. Register the new manifest together with the owner's explicit revision authorization, scope, revocation status and effective time. The candidate file cannot activate itself.",
        rollback="On withdrawal of this change request, disable dispatch and adoption under this revision. Recalculate the original rules from the two preceding packages and their historical references. Retain this round's originals, both ledgers and the affected receipts.",
        stage_acceptances=[],site_release_authority=False))
    def comparison(old,new):
        return [{"id":a["id"],"policy":b["revision_policy"],"prior_evidence_mode":b["prior_evidence_mode"],
                 "before":digest(canonical(a)), "after":digest(canonical(b)), "changed_original_fields":changed_fields(a,b)}
                for a,b in zip(old,new,strict=True)]
    payload("impact.json",dict(cards=comparison(oldcards["tasks"],cards),nodes=comparison(olddag["nodes"],nodes),
        case_ids=[r["id"] for r in accept["system_cases"]],source_requirements="trace.json",
        preserved_edges=sum(len(n["deps"]) for n in nodes),old_g1_subject=lock["historical_G1_effective"]["G1_subject"],
        affected_contracts=sorted({x for c in cards for x in c["inputs"] if "contract" in x.lower()}),
        decision_basis=[
            {"old":"The F3 dedicated enterprise SIT pilot.","new":"Read-only reference pilot, retain CAP01/02, apply P01-P08, stand-alone gold, competency, audit and stage confirmation of acceptance."},
            {"old":"Enterprise samples, on-site customer-specified data and account numbers were used as a necessary source of evidence for the F2/F4 generic acceptance standards.","new":"Reference subjects, services, synthesizing or licensing publicly available data can carry the common acceptance standard; original observations of examples of reference that are still generated in the field by execution, independent judgement and hard wire."},
            {"old":"Complete product acceptances and acceptances are based on claims to specific business customer examples.","new":"All original functions, usages and thresholds for complete generic products must be actually met; commitments to manufacturer/environment compatibility and specific sites should be narrowed to the extent that they are proven."}],
        counterexamples=["The total number of the same statements may mask key differences and still require an independent readback source.","The restoration of the same candidate in the reference environment is not supported by a failure area, cost or go-live authorization for any particular site.","Language material is publicly accessible and does not prove to be applicable for training, evaluation or redistribution."],
        alternatives=["Retention of mandatory enterprise input will block the replicability of generic authentication.","Simulation is seen directly as a phase through the loss of real execution, original thresholds and independent judgement.","The reference example of this revision is used to validate the distinction between product and site eligibility by specific declaration."]))
    payload("source-pins.json",pins)
    files["Development and Acceptance Revision.md"] = ("""# EAIEF formal baseline revision CR-F2-004

This revision applies to task cards for general products,F2 Technical Freeze,F3 isolate reference pilot and F4 full general product acceptance. Project leader approves the revision direction in this conversation. Original approval text, old package bytes, and approval scope can be traced back.[project leader original](owner-message.txt) · [source file summary](source-pins.json)

| Subject | Implementation Requirements |
|---|---|
| 160 Zhang task card | Execute each card according to the new version’s inputs, operations, dependencies, goals, tests, acceptance, and independent opinions. Record source of synthetic data registration, version or generator/seed and content summary. Public data must be verified for the applicable purposes, ownership, distribution restrictions, and evidence; if there is no licensing basis, synthetic data can be used instead. |
| F2 | 14 Grandpa ADR general adoption continues as applicable PoC Withdrawal, alternatives, costs, permissions, direct/indirect Q and independent opinion judgment.G1 two historical effective objects retained. general I Qualification is bound to the actual isolated reference instances executed; vendor versions, platform support, and distribution scope must have corresponding evidence. |
| F3 | Complete sequentially in the same named read-only reference instance CAP01/02 Slice verification, entry authorization, true execution, and signature. Applicable if Prior P01–P08, No entity path, independent answer key, audit, source readback, and recovery record. |
| F4 | completed six on the exact candidate CAP/Six CASE, four access, three controls, three entities,80 FR,54 use case/18 AC,14 PoC,32 Discovery and Applicability P0/P1 independent rectification acceptance.24×14×3 Each cell must have real execution evidence, complete business scoring, dual evaluation arbitration, and pre-registered thresholds. Four deployment modes and representative adapters are tested in the reference environment. |
| F5 | Named sites are deployed according to original deployment qualifications, responsibility positions, and regions/Keys, business and operations commitment, true recovery, and go-live/backout windows handled separately. Each site rechecks its own requirements I/D eligibility. |

Task cards and DAG Retain original number and all direct dependencies. scheduling according to each node’s revision_policy Re-examine the objects, versions, operations, periods, data, criteria, independent reviews, and applicable authorizations in the original evidence application mode. Synthetic subjects cannot serve as independent human signatures; two homologous results cannot serve as independent reviews.[Task card](tasks/session_cards.json) · [DAG](dispatch/dag.json) · [Scope](gates/scope_registry.json) · [PoC Exit](gates/poc_exit.json) · [Q In Role](gates/human_decisions.json) · [acceptance criteria](acceptance.json)

formal change based on F1.1《engineering baseline freeze and development authorization》,E1《issue rectification and change control》and E3 CR-F2-003. Table 2 of SIT Pilot and representative adaptation evidence sources will be updated according to this revision, and the original product requirements, contract results, prohibited events, and numerical quality boundaries will continue to apply. Object Summary in manifest.json Effective and withdrawal are determined by associated independent reviews and activation records. Candidate files do not issue any phase themselves. If withdrawn, the adoption rights of this revision will be closed, and the previous effective evidence and rules will be re-scheduled; both generated facts and new and old ledgers will be retained.[by-object impact, counterexamples, and alternatives](impact.json) · [old requirements line, semantics,FR Traceability to Use Cases](trace.json) · [machine rules](policy.json) · [Change Log](manifest.json)
""").encode("utf8")
    assert len(cards)==len(by_id)==160 and len(nodes)==588
    assert {n["id"]:n["deps"] for n in nodes} == {n["id"]:n["deps"] for n in olddag["nodes"]}
    assert len(accept["system_cases"])==54 and len(accept["acceptance"])==18 and len(accept["scenarios"])==6
    assert len(trace_map["functional_requirements"])==80 and len(trace_map["semantic_units"])==748
    prior={"plan_sha256":PLAN_PIN,"release_sha256":RELEASE_PIN}
    subject={"revision":REVISION,"previous":prior,"files":{p:digest(raw) for p,raw in sorted(files.items())}}
    payload("manifest.json", {"schema":"eaief-baseline-revision-v1","status":"CANDIDATE_FOR_INDEPENDENT_REVIEW",
                              **subject,"candidate_sha256":digest(canonical(subject))})
    return files


if __name__=="__main__":
    files=generate()
    verify=sys.argv[1:]==["--verify"]
    if sys.argv[1:] not in ([],["--verify"]):
        raise SystemExit("usage: generate_reference_revision.py [--verify]")
    for name,raw in files.items():
        target=OUTPUT/name
        if target.exists():
            if target.read_bytes()!=raw:raise SystemExit("Existing immutable candidate differs: "+name)
        elif verify:
            raise SystemExit("Missing revision member: "+name)
        else:
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open("xb") as fp:fp.write(raw)
    print(json.loads(files["manifest.json"])["candidate_sha256"])
