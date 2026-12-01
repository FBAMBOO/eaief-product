"""Build the offline final-stage questionnaire from registered project evidence."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


RETURN = "evidence/admission/project-development/returns/20261126T053622Z"
ARCHIVE = f"{RETURN}/source.zip"
REVIEW = f"{RETURN}/independent-material-review.json"
MATRIX = "evidence/synthetic-acceptance/20261130/ac-matrix-003.json"
HANDOFF = "evidence/isolated-development/20261130/integration/F5-handoff-001/manifest.json"
REQUESTS = "evidence/admission/requests.json"
BASELINE = "evidence/baselines/baseline-lock.json"
DECISIONS = "evidence/admission/project-development/owner-decisions.json"
ISOLATED = "evidence/isolated-development/20261130"
LEDGER = f"{ISOLATED}/ledger.json"
BINDINGS = f"{ISOLATED}/bindings.json"
CANDIDATE = f"{ISOLATED}/product-candidate/EAIEF-SIM.zip"
CANDIDATE_REVIEW = f"{ISOLATED}/product-candidate/readback.json"
Q06 = "evidence/W06-T03/q06-handoff.json"


def field(key, label, value="", hint=None):
    result = {"id": key, "label": label, "value": value}
    if hint:
        result["hint"] = hint
    return result


def item(key, title, description, fields, group=None):
    result = {"id": key, "title": title, "description": description, "fields": fields}
    if group:
        result["group"] = group
    return result


# Curated summaries avoid exposing account identifiers, per-person rows and private URLs.
MATERIAL_NOTES = {
    'ENTRY-I-IDENTITY': ('Identity and permissions', 'Record the controlled test principal, policy version, revocation process and observation path.'),
    'ENTRY-I-SOURCE': ('Operational data sources', 'Identify the authorized source, date convention, snapshot, watermark and independent readback.'),
    'ENTRY-I-MODEL': ('Models and accounts', 'Identify the model version, runtime account reference and tool permissions.'),
    'ENTRY-I-ACTION': ('Business actions and compensation', 'Identify each reversible target, the independent readback and the compensation procedure.'),
    'ENTRY-I-REPORT': ('Reporting platform', 'Identify the candidate, reporting destination, adapter version, evaluation window and authorization.'),
    'ENTRY-I-KNOWLEDGE': ('Knowledge and retention', 'Identify source, consumers, retained objects, revocation deadline and backup scope.'),
    'ENTRY-I-OPERATIONS': ('Operations and recovery', 'Record the topology, resources, load, backup scope, service objectives and recovery targets.'),
    'ENTRY-I-EVALUATION': ('Business evaluation', 'Identify an independent reference, seal the blind sample and preregister thresholds and disclosure conditions.'),
    'Q01': ('Scenarios and business actions', 'Identify the decision to be made, the authorized actions and their scope.'),
    'Q02': ('Identity and authorization', 'Record the approver and bind each independent role to its subject under review.'),
    'Q03': ('Geography and data boundaries', 'Record authorized use, regional replication, external publication and retention periods by operation.'),
    'Q04': ('Capacity, service objectives and budget', 'Register the approved budget, capacity, peak load, service objectives and recovery targets.'),
    'Q05': ('Sources, watermarks and time', 'Identify the evaluation windows, population, grouping, numerator, denominator and source watermark.'),
    'Q06': ('Reference results and evaluation', 'Record the independent reference, blind samples and preregistered thresholds.'),
    'Q07': ('Hosts and models', 'Register host and interface versions, model configuration and measured usage.'),
    'Q08': ('Business actions and compensation', 'Bind each action to its target, approval, idempotency key, readback and compensation procedure.'),
    'Q09': ('Platforms and adapters', 'Identify the approved reference environment, interfaces and independent report comparison.'),
    'Q10': ('Knowledge and revocation', 'Identify retention targets, time limits, backup coverage and evidence of recovery.'),
    'Q11': ('Licensing, operations and support', 'Verify component licenses and support periods for the selected runtime versions.'),
    'W12-T02': ('Reference answers and raters', 'Seal the holdout and register two independent raters, an adjudicator, unblinding rules and thresholds.'),
}
STAGE_TITLES = {"F3-SLICE": "Pilot Slices", "ENTRY-F3": "Pilot admission", "RUN-F3": "Pilot run", "F3": "Pilot signature and receipt", "F4": "complete product acceptance"}
SCOPE_TITLES = {
    "S-SCOPE-W12-T04": "Independent business evaluation", "S-SCOPE-W12-T11": "Summary of complete acceptances and inspections",
    "S-SCOPE-W12-A09": "AC-09 Enterprise comparison", "S-SCOPE-W12-A10": "AC-10 Enterprise Works",
    "S-SCOPE-W12-F18": "Analysis reconciliation", "S-SCOPE-W12-F19": "Engineering products and data contracts",
    "S-SCOPE-W12-F22": "Models and assessment conditions", "S-SCOPE-W12-H01": "Independence to set aside and score",
}


def build(root: Path) -> dict:
    root = Path(root)
    ledger = json.loads((root / LEDGER).read_bytes())
    registry_pin = ledger["project_inputs"]["registry"]
    candidate_review = json.loads((root / CANDIDATE_REVIEW).read_bytes())
    source_names = {
        ARCHIVE: "11 Month 26 Date of registration 33 Preparation materials and two annexes", REVIEW: "Prepare for independent verification of materials",
        MATRIX: "54 examples of last system verification", REQUESTS: "Questions, name pilot and stage Acceptance and inspection criteria Requirements",
        BASELINE: "Signed Baseline & G1 Object", DECISIONS: "14 internal candidates for responsible decision",
        HANDOFF: "Four deployment modes' handover list",
        f"{ISOLATED}/execution-and-consolidated-review.md": "Cross-check the development results of this round with the uniform signature review",
        LEDGER: "160 taskcard technology LEDger and locked internal log source",
        registry_pin["path"]: "Internal scope and independent review documented",
        Q06: "W06-T03 Enterprise Q06 Compensatory Details",
        BINDINGS: "Synthetic candidate for this round, use example bound to",
        CANDIDATE: "Current round of fixed synthetics candidate, for internal use only",
        CANDIDATE_REVIEW: "Re-entry of synthetics candidates in new directories",
    }
    sources = [{"title": title, "path": path, "sha256": hashlib.sha256((root / path).read_bytes()).hexdigest()}
               for path, title in source_names.items()]
    digests = {r["path"]: r["sha256"] for r in sources}
    bindings_pin, = [r for r in ledger["input_pins"] if r["path"] == BINDINGS]
    for ref in [registry_pin, bindings_pin, {"path": CANDIDATE, "sha256": candidate_review["candidate_sha256"]}]:
        if digests[ref["path"]] != ref["sha256"]:
            raise ValueError(f"This round of technical ledger or candidate recurrence records does not match the description record {ref['path']}")
    registry = json.loads((root / registry_pin["path"]).read_bytes())["records"]
    later_scopes = []
    for key, row in sorted(registry.items()):
        peer = "R-" + key.removeprefix("S-")
        if (key.startswith("S-SCOPE-") and row["status"] == "ACCEPTED"
                and peer in row["upstream_receipts"] and registry[peer]["status"] == "ACCEPTED"
                and row["evidence"]["raw"]["path"].startswith("owner-inputs/")):
            later_scopes.append(row["scope_id"])
    q06 = json.loads((root / Q06).read_bytes())
    review = json.loads((root / REVIEW).read_bytes())
    if sources[0]["sha256"] != review["zip_sha256"]:
        raise ValueError("The package does not match the independently verified data")
    members = {entry["name"]: entry["sha256"] for entry in review["member_files"]}
    with ZipFile(root / ARCHIVE) as archive:
        def document(prefix):
            name, = [name for name in members if name.startswith(prefix)]
            raw = archive.read(name)
            if hashlib.sha256(raw).hexdigest() != members[name]:
                raise ValueError(f"The summary of the preparatory material is not consistent {name}")
            return json.loads(raw)

        human = document("EAIEF-response-")
        f4 = document("EAIEF-F4-test-admission-materials-")
        a10 = document("Quote Annex/EAIEF-W12-A10-")["entries"][0]["material"]
        a09 = document("evidence/admission/sit-preparation/AC09-")

    baseline = json.loads((root / BASELINE).read_bytes())["historical_G1_effective"]
    requests = json.loads((root / REQUESTS).read_bytes())
    owner_decisions = json.loads((root / DECISIONS).read_bytes())["decisions"]
    matrix = json.loads((root / MATRIX).read_bytes())
    handoff = json.loads((root / HANDOFF).read_bytes())
    answers = {r["item_id"]: r["fields"] for r in human["answers"]}
    permits = {r["node_id"]: r["material"] for r in f4["entries"]}
    if set(answers) != MATERIAL_NOTES.keys() | STAGE_TITLES.keys() or permits.keys() != SCOPE_TITLES.keys():
        raise ValueError("33 records. Subject changes. Request review of prefills.")
    materials = []
    for key, data in answers.items():
        if key in STAGE_TITLES:
            title, summary = STAGE_TITLES[key], data["remaining"]
        else:
            title, summary = MATERIAL_NOTES[key]
        materials.append({"id": key, "title": title, "summary": summary})
    materials.extend({"id": key, "title": SCOPE_TITLES[key], "summary": data["needed"]}
                     for key, data in permits.items())

    owner = answers["ENTRY-I-SOURCE"]["authority_id"]
    groups = [
        item("SECURITY", "Independent security assessment", "For sharing AC-02-N, AC-11-P and AC-11-N. You can fill in the location of the controlled report where the assessment has been completed and record the responsible party with the to-do if you have not yet done so.", [
            field("reviewer", "Head of independent evaluation and signing-in"),
            field("scope", "Environment, candidate version and scope approved for assessment"),
            field("window", "Evaluate window and time zone"),
            field("authorization", "Authorisation of record or verifiable location"),
            field("report", "Independent report location, version or report"),
        ]),
        item("SIT", "Enterprise SIT Common Materials", "For AC-09-P and AC-10 Three examples shared. Historical windows and development benchmarks are derived from original preparation materials, please verify their applicability to the candidates for this round.", [
            field("owner", "Project and field focal points", owner),
            field("environment", "Recorded SIT environment", a10["environment"]),
            field("window", "Window and Time Zone in Raw Materials", f"{a10['window_start']} to {a10['window_end']}({human['timezone']})"),
            field("operations", "Registered report operating ranges", a10["operation"]),
            field("baseline", "Historical development benchmarks", a10["version"]),
            field("candidate", "Candidate branch, submission, build number and type"),
            field("authorization", "Controlled records of the current round of objects, executing subjects, on-site permits and independent readback privileges", hint="The location and scope of application of existing confirmation records may be filled in."),
            field("gold", "AC-10 reference report", a10.get("oracle_ref", "")),
        ]),
    ]
    comparison = a09["comparison"]
    windows = ",".join(" to ".join(pair) for pair in comparison["windows_inclusive"])
    totals = ";".join(f"{period} of {r['manager_groups']} Group {r['employee_days']:,} Staff days,{r['production_hours']} Production hours"
                      for period, r in a09["period_totals"].items())
    cases = [
        item("T-AC02-N", "Source & Policy Certificate Validation", "There are permissions to read and old versions only. The results of the processing are subject to verification by the independent evaluator.", [
            field("record", "Independent validation of findings, audit records and positioning of the example"),
        ], "SECURITY"),
        item("T-AC09-P", "Reconciliation between manager efficiency and working hours", "There are already two windows in which managers group their historical working hours; the processing, working hours and group-by-group review at the site with watermark is yet to be completed.", [
            field("period", "Date and Operations Cluster", f"{windows}, Including the beginning and end of the day,{comparison['timezone']} {comparison['date_column']}, by {comparison['group_by']} Summary"),
            field("measure", "Confirmed calculator", "\n".join(comparison[k] for k in ("numerator", "denominator", "efficiency"))),
            field("comparison", "Historical denominator contrast", totals),
            field("mapping", "SIT Snapshot Watermark and Reference to Watermark Staff Manager"),
            field("readback", "Manager/day independent processing volume and production hours readback record"),
            field("reconciliation", "Records of the zero denominator, missing keys, time boundary, differences and responsible verification"),
        ], "SIT"),
        item("T-AC10-P", "Report construction and release of positive results", "On the same candidate verify operations key, line-by-line expectations, CI and target readback.", [
            field("receipt", "CI Runs, Independent Reviews, Target Audits and Key-by-Keys Report Readback Reference"),
        ], "SIT"),
        item("T-AC10-N", "Refusal to remain as it is", "To verify the denial record of the controlled SIT, the independent readback of the target and the source audit.", [
            field("receipt", "denied CI records, readback and source audit references"),
        ], "SIT"),
        item("T-AC10-R", "Return after Version Change", "To be verified The old approval lapses, changes the artifact and target state. Reverts the old version readback when applicable.", [
            field("receipt", "Submits readback references with artifice data, relying impact, version change audit and target"),
        ], "SIT"),
        item("T-AC11-P", "Independent verification of authorized boundaries", "There are records of daily refusals and limited access to knowledge sources. To be reported independently, the fixed strategy is to implement the border.", [
            field("record", "Reference to coverage, audit and independent findings of this evaluation"),
        ], "SECURITY"),
        item("T-AC11-N", "Cross-channel privileges and audit clearance", "There is already an inspection of the content component. To be independently reported verify the results of the rejection and corresponding audit of the fixed acceptance and inspection range.", [
            field("record", "Independent findings from cross-channel assessments, unresolved items and audit references"),
        ], "SECURITY"),
    ]
    residual = {r["id"] for r in matrix["rows"] if r["status"] == "PARTIAL_LOCAL_EVIDENCE"}
    if residual != {row["id"] for row in cases}:
        raise ValueError("Changes in the system to be filled with a matrix of examples")

    approved = "\n".join(f"{r['batch']} / {r['scope_id']} / SHA-256 {r['subject_sha256']}"
                         for r in owner_decisions if r["decision"] == "APPROVE")
    q_fields = []
    for question in requests["questions"]:
        key = question["id"]
        if key in answers:
            label, prefill = MATERIAL_NOTES[key]
        else:
            label, prefill = "Conflict and exceptions to organizational compliance", question["existing"]
        q_fields.append(field(key, f"{key} · {label}", prefill, question["required_from_owner"]))
    f2 = item("F2", "Remaining Fixed with ADR", "A record of G1 signatures and internal candidates is available. Please indicate the precise range of the proposed item, the independent evaluation and the signing of the article, or the question of reopening.", [
        field("g1", "G1 Valid sub-scope and object", ",".join(baseline["effective_scope"]) + " / SHA-256 " + baseline["G1_subject"]),
        field("development", "Internal development decisions already in place", approved),
        field("registered", f"Follow-up registered {len(later_scopes)} Internal development scope of the item",
              ",".join(later_scopes) + f"\n For an original registration and an item-by-person summary, see {registry_pin['path']},SHA-256 {registry_pin['sha256']}."),
        field("isolated_candidate", "Synthetic candidate and binding of the current round",
              f"Only for synthetic data and internal content environment.{CANDIDATE},SHA-256 {digests[CANDIDATE]}.\n{BINDINGS},SHA-256 {digests[BINDINGS]}."),
        field("scope", "ADR subranges, candidate versions and exclusions to be fixed in this round"),
        field("review", "Individual independent technical evaluation, experiments, application Q decision and original positioning"),
        field("signatures", "Right of signature, original signature, status, time and channel of withdrawal"),
        *q_fields,
    ])
    f3 = item("F3", "Read-only pilot with name", "CAP-01 and CAP-02 cover P01-P08. The same object is used for slices, entrances, physical tests, independent readback and confirmation of receipt records.", [
        field("coordinator", "registered coordinator", answers["F3"]["coordinator"]),
        field("pilot", "Pilot environment and capacity boundary", requests["stages"]["RUN-F3"]["detail"]["environment"] + ",CAP-01 / CAP-02"),
        field("registered", "Registered pilot preparation materials",
              f"{ARCHIVE}: link the authorized F3-SLICE, ENTRY-F3, RUN-F3, F3, ENTRY-I-IDENTITY and ENTRY-I-SOURCE records to the selected pilot."),
        field("slice", "Name of pilot audience, candidate, source/identity and business standard answer"),
        field("entry", "Name authorizations, executing agents, window time zones and recycling records"),
        field("evidence", "P01-P08 on-site and stand-alone operations Recalculation of originals"),
        field("signatures", "Persons responsible for receipt and inspection, confirmation of receipt/return of originals and time", hint="existing signed original can be directly registered with its storage location, version, digest, effective scope, and signing date."),
    ])
    f4_gate = item("F4", "complete product acceptance", "Full scope, 7 open-ended examples, independent leave for assessment, site suitability and disposal of deficiencies need to be remitted into W12-T11.", [
        field("coordinator", "registered coordinator", answers["F4"]["coordinator"]),
        field("coverage", "Freezing cover requirements", requests["stages"]["F4"]["detail"]["steps"][0]),
        field("registered", "Operational assessment and engineering readiness materials recorded",
              f"{ARCHIVE}: link the W12-T02, F4 and W12 preparation records. Use {MATRIX} for case-level evidence."),
        field("q06", "W06-T03/Q06 Operational Standard Answers and Evaluation Requirements", "\n".join(q06["open_materials"]) + f"\n Original artifact {Q06}"),
        field("rater", "Named division of labor for two independent business scorers and independent arbitrator"),
        field("holdout", "Company holdout set sealed preservation, blinding rules, pre-registration thresholds and independent rating of records by two reviewers"),
        field("results", "Quoted in a summary of evidence of system usage, scene, dedicated, actual suitability and deployment"),
        field("defects", "P0/P1 Closure, retroactivity and independent review records"),
        field("signatures", "Complete product review, W12-T11 and F4 confirmed receipt", hint="existing signed original can be directly registered with its storage location, version, digest, effective scope, and signing date."),
    ])
    modes = {"local": "Local", "private": "Private clouds", "public": "A cloud", "hybrid": "Hybrid."}
    mode_fields = [field(mode, f"{modes[mode]}Mode Site Decision and Original", hint="Fill in the site, area, tenant, candidate, named manager, live exercise, go-live, and back window and permission.")
                   for mode in handoff["profiles"]]
    actions = "\n".join(f"{row['action']} · {row['required_roles']} · {row['evidence_needed']}" for row in handoff["field_actions"])
    f5 = item("F5", "Four modes of acceptance and release", "There are four models for handing over packages and restoring records.", [
        field("handoff", "Existing isolated handover artifacts", f"{handoff['archive']} / SHA-256 {handoff['archive_sha256']}"),
        field("actions", "On-site position and pending engagement", actions),
        *mode_fields,
        field("slo", "Signature references to official SLO, RPO/RTO, budget and alarm thresholds at each site"),
        field("signatures", "Originals of security compliance, service delivery, budget procurement and mode-by-mode publication for parties responsible for operations"),
    ])
    result = {"groups": groups, "cases": cases, "gates": [f2, f3, f4_gate, f5],
              "materials": materials, "sources": sources}
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    result["catalog_sha256"] = hashlib.sha256(encoded).hexdigest()
    return result
