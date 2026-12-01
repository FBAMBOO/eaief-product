"""Build the immutable CR-F2-005 change from its verified CR-F2-004 predecessor."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PRIOR = ROOT / "baseline-revisions/CR-F2-004"
REVISION = "CR-F2-005"
OUTPUT = PRIOR.parent / REVISION
PRIOR_PIN = "7ea23edbf61c24a714b0f9421d2709fa260ba7915137864fcaa34158bd3ad23a"
PRIOR_MANIFEST = "772873798b314142cd0224c2e1a6fb113e781ad03819ca5186d821520e1dda87"
OWNER = "Continue to use synthetic or licensed public data and remove the prefix conditions for manual approval, actual rating and manual filling of windows. Accept and accept better performing programs or pre-fixed standard answers, isolated execution, independently recalculated and traceable evidence, versions, windows and results are automatically recorded by the system."
ADMISSION = "The scheduler checks direct dependencies, the operation under review, the isolated instance, the source of the data and available permissions. It binds the candidate digest, inputs, limits and recorded execution window."
RECALC = "An independent verifier recalculates the result from raw inputs, sources and product outputs. It checks the result against answers frozen in advance or the preregistered rule for paired comparisons under identical conditions."
ADOPT = "Verify each original mandatory threshold, every required observation and the independent recalculation receipt. Record acceptance, failure or insufficient evidence."
SCORE = "Prefix the independent standard answer or compare indicators, directions, weights, costs and thresholds. Layers set aside and developed aresolated, recalculated independently, differences and failures."
CONTROL = "policy.json#system_control"


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def pin(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


def mode(node):
    if node["revision_policy"] != "generic_reference":
        return node["revision_policy"]
    if node["kind"] == "signature":
        return "automatic_admission" if "PERMISSION" in node["level"] else "automatic_adoption"
    if node["kind"] in ("review", "assessment"):
        return "independent_recalculation"
    return "isolated_execution"


# Translate acceptance-workflow terms only. Product operations can themselves involve
# approvals, experts, witnesses or arbitration and must still be exercised as designed.
TERMS = {
    "different from implementers, QA/Review Session with frozen expected and independent observation ends. Business judgments involve business dual review and arbitration; reviewers cannot act as signatories for acceptance.": RECALC,
    "Independent QA/Assessment Agent; Blind Test Gold Provided by an Independent Custodian Different from Implementer/Runner, Two Business Reviewers Independently Judge, Arbitrate if Necessary.": RECALC,
    "separate authors, independent dual reviews, arbitrations, and custodians, reserve business confirmations, blindings, unsealing times, and return procedures, do not fabricate real values": "run the sealed, test product, and independent recalculation procedures separately, recording the system time for unmasking, opening, handling differences, and retries.",
    "Access to practical double-evaluation and arbitration": "Obtain actual scores, independent recalculations and discrepancy records",
    "Sealed by an independent custodian": "Sealed by isolation preservation procedure",
    "By standard answer Depositary Verification Time of signature/opening": "Commitment/opening time by independent process",
    "BAP arbitration": "Individual program rating and recalculation",
    "single model evaluator hard to prove objective effectiveness; comprehensive dual evaluation costly, leave subjective tasks to business, contentious arbitration; certainty source values independently reconciled.": "Model reviewers must have independent fixed answers or frozen control evaluation criteria; deterministic source values must be independently reconciled on a per-key basis.",
    "Two experts and adjudication, etc. are still required for official scoring.": "The official rating must be recalculated according to a fixed standard independent procedure",
    "Two independent operational experts, adjudication": "Independent scoring and differences Recalculation Program",
    "Two independent scorers, adjudication": "independent scoring procedure, controlled difference log",
    "Two independent numerators, arbitration": "independent scoring procedure, controlled difference log",
    "Approved reference operational tasks/independent experts, independent rating by two reviewers": "Pre-registration Reference missions, independent process ratings and recalculations",
    "Two independent experts and arbitration": "Independent scoring program and recalculation program version",
    "Two independent business scorers": "Independent process rating",
    "Standard answers/Double evaluation and award": "Prior independent standard answers or fixed comparative rules and procedures Recalculation",
    "Business double-evaluation and arbitration": "Independent procedure for standard answers or comparative rules Recalculation",
    "Blind evaluation of arbitration agreements": "Blindness, independent recalculation, protocol.",
    "Double-appraisal signature": "Rating and recalculation of programs",
    "Double-evaluation differences and arbitration": "Independent procedures Recalculation Differences and disposals",
    "Double-evaluation records and necessary arbitration": "Programme scoring, independent recalculation, recording and disposal of discrepancies",
    "Both examiners rate 100% independently, and the dispute is either adjudication or reservation unsolved": "100 per cent coverage of the independent process, with differences subject to review and retention pending",
    "Record two independent judgments, disagreements, adjudication and verifiable evidence": "Record ratings and independent processes Recalculation, discrepancies and verifiable evidence",
    "Hidden mandates with independent experts/reviews": "Hiding task with an independent standard answer or pre-locking comparative rule",
    "independent refereed business expert blind task": "An independent blind detection mission that pre-locks standard answers or comparative rules",
    "First, the independent expert seals it": "First sealed by an independent program",
    "The experts must be ahead of achieving a sealed preservation, an independent reference mission.": "Pre-enclosed independent reference mission",
    "BALANCE OF OPERATIONS": "independent procedure scoring recalculation", "Double evaluation": "independent procedure scoring recalculation",
    "Standard answer available / Expert": "Existing answer key and independent procedures", "Operational approval": "System freezes in advance",
    "owner-approved independent gold": "preregistered independent oracle",
    "Submission of candidatures for signatories": "Submit candidatures and independent recalculations for system verification",
    "Press signature Q06": "Q06 fixed as before", "The budget was actually approved": "Prior to budget events, fixed and actually tested, spending up to the maximum",
    "Right to sign a product": "System validation accepted", "Bleeding assessment of business specialists": "Operational tasks stand-alone process rating",
    "Two other business parties and the adjudicating party are involved in the subjective judgement of the operation": "Use of pre-fixed calculator criteria in relation to subjective judgement",
}


def translate(obj):
    if isinstance(obj, list):
        return [translate(v) for v in obj]
    if isinstance(obj, dict):
        if (obj.get("revision_policy") in ("historical", "site_release") or
                "historical_source" in obj or ("object" in obj and "sha256" in obj)):
            return deepcopy(obj)
        return {k: translate(v) for k, v in obj.items()}
    if isinstance(obj, str):
        for a, b in TERMS.items():
            obj = obj.replace(a, b)
    return obj


def revise(row, file, key):
    if row["revision_policy"] != "generic_reference":
        return deepcopy(row)
    result = translate(row)
    result["predecessor"] = {"object": "baseline-revisions/CR-F2-004/" + file + "#" + key, "sha256": pin(row)}
    result["acceptance_control"] = CONTROL
    result["prior_evidence_mode"] = "REASSESS_EQUIVALENT_RECEIPTS"
    return result


def update_card(card, policy):
    if policy == "site_release":
        return
    card["execution_policy"] = policy
    card["current_status"] = "Consult the scheduling ledger for this revision"
    card["start_check"] = ADMISSION
    card["session_identity"] = "For each dispatch, record task_id, attempt, the controlled program version, candidate digest, environment, principal, operation, inputs, automatically recorded start and end times, and outcome."
    card["review"]["reviewer"] = RECALC
    card["rework"]["pass_condition"] = ADOPT + "Reverification of affected ranges, versions, data, standard answers or available permissions as they change."
    card["scope_requirements"]["subject_coverage_note"] = ADMISSION + "Each operation retains a separate scope and a retroactive receipt."
    if card["id"] == "W12-H01":
        card["title"] = "Independent holdout scoring against preregistered rules"
        card["test_method"][0] = "validate pre-sealed summary of standard answers or comparison protocols, sequence of unsealing, cross-partition reoccurrence, and training contamination. Independently recalculate stratified and clustered intervals, anomalies, and divergences from original outputs."
        card["review"]["independent_check"] = card["test_method"][0]


def generate():
    raw = (PRIOR / "manifest.json").read_bytes()
    assert sha256(raw).hexdigest() == PRIOR_MANIFEST
    prior = json.loads(raw)
    assert pin({k: prior[k] for k in ("revision", "previous", "files")}) == PRIOR_PIN == prior["candidate_sha256"]
    source = {}
    for name, digest in prior["files"].items():
        raw = (PRIOR / name).read_bytes()
        assert sha256(raw).hexdigest() == digest, name
        if name.endswith(".json"):
            source[name] = json.loads(raw)
    out = {}
    dag_file, cards_file = "dispatch/dag.json", "tasks/session_cards.json"
    dag = deepcopy(source[dag_file])
    policies = {n["id"]: mode(n) for n in dag["nodes"]}
    cards = []
    for old in source[cards_file]["tasks"]:
        card = revise(old, cards_file, old["id"])
        update_card(card, policies[card["id"]])
        cards.append(card)
    by_id = {c["id"]: c for c in cards}
    out[cards_file] = encoded(dict(schema_version=REVISION, basis="policy.json", tasks=cards))
    for idx, old in enumerate(source[dag_file]["nodes"]):
        node = revise(old, dag_file, old["id"])
        if node["revision_policy"] == "generic_reference":
            key = node["id"]
            kind = policies[key]
            node["execution_policy"] = kind
            if key in by_id:
                node["detail"] = deepcopy(by_id[key])
                node["title"] = by_id[key]["title"]
            if kind in ("automatic_admission", "automatic_adoption"):
                node["role"] = "Isolated admission verifier" if kind == "automatic_admission" else "Procedure for Registering Based on Independent Recalculation Acknowledgments"
                node["detail"]["decision_method"] = ADMISSION if kind == "automatic_admission" else ADOPT
                if "instruction" in node["detail"] and key.startswith(("S-A", "S-SCOPE-")):
                    node["detail"]["instruction"] = node["detail"]["decision_method"]
            elif kind == "independent_recalculation":
                node["role"] = "Independent recalculation"
            if "signatories" in node["detail"]:
                node["detail"]["signatories"] = "system auto-records reviewed operations and independent program versions"
            if key == "ENTRY-F3":
                node["detail"]["steps"] = [ADMISSION, "Readback with example slices, independent identity tests, limits, recycling methods and licensed sources."]
            if key == "F3":
                node["detail"]["steps"] = ["Independent recalculation of pilot observations, individual hard gates, differences, and recovery records, then system's re-consideration or rejection"]
        dag["nodes"][idx] = node
    dag.update(version=REVISION, semantics="Preserve all direct dependencies, product functions and mandatory quality thresholds. Verify and register generic items under execution_policy and policy.json. Qualify each deployment site separately.")
    out[dag_file] = encoded(dag)

    groups = {"acceptance.json": {k: "id" for k in source["acceptance.json"]},
              "gates/poc_exit.json": {"selection_rules": "poc", "assertions": "id"},
              "gates/scope_registry.json": {"effective": "scope_id", "proposals": "scope_id",
                                           "enterprise": "gate_id", "deployment": "gate_id", "work_package_permissions": "wp"},
              "gates/human_decisions.json": {"decisions": "id", "new_scope_decisions": "id"}}
    for file, keys in groups.items():
        doc = deepcopy(source[file])
        for group, field in keys.items():
            for i, old in enumerate(source[file][group]):
                row = revise(old, file, group + "/" + old[field])
                if group == "enterprise":
                    row["signatories"] = "System automatically registers isolated instances, applicability ranges, independent procedures, and execution windows."
                if group == "proposals":
                    row["organization_approval"] = "system adoption triggered by independent record review"
                if group == "decisions":
                    row["preflight_inputs"] = SCORE if row["id"] == "Q06" else row["required_from_owner"]
                    for k in ("required_from_owner", "authority_reference", "answer", "valid_from", "expires"):
                        row.pop(k, None)
                    row["decision_method"] = ADMISSION
                if group == "new_scope_decisions" and old["revision_policy"] == "generic_reference":
                    for k in ("signer", "authority", "decision", "date", "qa_roles"):
                        row.pop(k, None)
                    row["decision_method"] = ADOPT
                doc[group][i] = row
        if "version" in doc:
            doc["version"] = REVISION
        if "baseline" in doc:
            doc["baseline"] = REVISION
        if file.endswith("human_decisions.json"):
            doc["instructions"] = "Follow the Q and the range number, the program prefixes the applicable values and verifies the source and automatically issues the internal results based on the original evidence."
        if file.endswith("scope_registry.json"):
            doc["scope_status_source"] = "Verify scope and status against this revision's central ledger, available assets and dependencies."
        out[file] = encoded(doc)
    policy = deepcopy(source["policy.json"])
    policy.update(revision=REVISION, independent=RECALC, f4=translate(policy["f4"]),
                  activation="Determine activation time from the owner's change instruction, revision manifest, independent recalculation and central activation record.",
                  rollback="On withdrawal, stop new dispatches, restore CR-F2-004 and its effective ledger, and retain both revisions' original records.")
    policy["system_control"] = dict(
        applies_to="generic_reference", manual_item_approval=False, named_human_scoring=False,
        manual_window=False, allowed_data=["synthetic", "licensed_public"], scope="F2–F4 and generic task cards",
        admission=ADMISSION, recalculation=RECALC, adoption=ADOPT,
        precedence="Apply this control consistently to the revision's generic subjects and inherited criteria. In the generic project workflow, carry out sign-off and named approval as system admission or adoption, independent review as independent programmatic verification, and named windows as automatic time records. Test the product's approval, authorization, audit, denial, revocation, separation of duties and conflict handling as delivered to its users.",
        oracles={
            "fixed_answer": "Before prediction, freeze the tasks, strata, independent answer key or deterministic source, matching rules, thresholds and digests. Compare raw outputs with expectations by key. The independent recalculation program must read the raw records separately.",
            "paired_comparison": "Before running, freeze the candidate and control, identical tasks and seeds, cost and safety limits, metric direction, scope, weights, difference threshold, interval, tie rule and missing-data treatment. Adopt a winner only when paired observations under identical conditions meet the preregistered winning rule and original mandatory gates. Where differences are insignificant, tied or unsupported, record no winner under the preregistered rule."},
        hard_conditions="Apply each original business, quality, cost, safety and licensing threshold. Score failed strata, missing cells, budget overruns and prohibited events under the original rules. A program's own declaration or an answer key filled in from predictions cannot establish acceptance.",
        registration=["baseline_sha256", "candidate_sha256", "operation", "reference_instance", "dataset_manifest",
                      "protocol_or_answer_digest", "runner_and_verifier_versions", "scope_limits",
                      "opening_utc", "observed_start_utc", "observed_end_utc", "raw_evidence_digests", "result"],
        window_rule="Before execution, register effective resources, permitted operations, budget and start time against the run manifest and candidate version. Record the end on completion, revocation, resource expiration or limit exhaustion. Start a new attempt after expiration and assess previous receipts within their original windows.",
        lifecycle="Retain commands, inputs, raw observations by key, outputs, discrepancies, costs, latency and independent recalculations. Record missing prerequisites explicitly. Distinguish failure, unexecuted work, insufficient evidence and pass. External access or vendor-specific claims require a corresponding actual instance. Handle F5 at the site.")
    out["policy.json"] = encoded(policy)
    out["owner-message.txt"] = OWNER.encode()
    trace = deepcopy(source["trace.json"])
    for finding in trace["findings"]:
        finding["still_required"] = translate(finding["still_required"])
    out["trace.json"] = encoded(trace)
    out["source-pins.json"] = encoded({"previous_revision": prior["revision"], "previous_candidate": PRIOR_PIN,
        "manifest": {"path":"baseline-revisions/CR-F2-004/manifest.json", "sha256":PRIOR_MANIFEST},
        "files":prior["files"]})
    def impacts(old, new):
        return [{"id": a["id"], "policy": b["revision_policy"], "before": pin(a), "after": pin(b),
                 "changed_fields": sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))}
                for a, b in zip(old, new, strict=True)]
    edges = sum(len(n["deps"]) for n in dag["nodes"])
    assert edges == 2463 and len(cards) == len(by_id) == 160 and len(dag["nodes"]) == len(policies) == 588
    assert all(a["deps"] == b["deps"] for a, b in zip(dag["nodes"], source[dag_file]["nodes"], strict=True))
    out["impact.json"] = encoded(dict(cards=impacts(source[cards_file]["tasks"], cards), nodes=impacts(source[dag_file]["nodes"], dag["nodes"]),
        node_execution_modes=dict(Counter(policies.values())), preserved_edges=edges, previous_revision=prior["revision"],
        case_ids=[r["id"] for r in source["acceptance.json"]["system_cases"]], source_requirements="trace.json",
        change="Replaces the item admission and the scoring of evidence, following the original quality threshold, product authorization process, scope of development, independent observation and site boundary."))
    out["Development and Acceptance Revision.md"] = """# EAIEF formal baseline revision CR-F2-005

Project Manager will change the individual approvals, real-name scoring, and hand-filled windows in the general product track to system registration. Applicable To 160 On Task Card and F2–F4,F5 Each Site’s Additional.[project leader original](owner-message.txt) · [Previous Version Summary](source-pins.json)

| Scope | Acceptance Criteria |
| --- | --- |
| Data and Scope | Bind synthetic generators, seeds, content summaries, or public sources, versions, applicable licenses, and purposes. System verify controlled isolated instances, available permissions, precise operations, budgets, and dependencies. |
| independent acceptance | Lock the standard answers before operation, or lock the matching candidates and controls, costs, safety limits, indicators, and winning rules. Isolate live runs, independent programs read original inputs and outputs for re-calculation. Record differences and unresolved issues when not meeting winning conditions. |
| Scheduling and Evidence | System register candidates, agreement summaries, operation windows, commands, keystroke original observations, independent review program versions, and results. Scope changes, overlimits, or resource expiration require re-verification. Product’s own approval, rejection, and withdrawal actions still require case validation. |
| F2 and F3 | F2 On Par With ADR and PoC original hard gate, alternative,Q and dependent recalculation.F3 executed on the same read reference instance CAP01/02, Slice binding, independent standard, readback, audit, and recovery record. |
| F4 | applied on the same complete candidate for all 80 items FR,54 each system use case,18 items AC,6 a scenario,14 items PoC,32 Item Discovery, Six CAP, Four access points, three controls, three entities, and four deployment modes are verified one by one.24×14×3 The complete matrix retains evidence, costs, and failures in each cell. original numerical values remain applicable. |
| F5 and Specific Platform | Named platform support must be verified by corresponding actual implementation. Specific site permissions, go-lives, rollbacks, compliance, responsible parties, and resources are handled independently. |

This revision retains the original node and all direct dependencies. Match versions, data, actual operations, original observations, criteria, and independent review against each object when adopting evidence. Historical signatures and old windows are saved within the original scope. Official effectiveness is determined by central registration and the candidate’s independent verification.[Task card](tasks/session_cards.json) · [scheduling diagram](dispatch/dag.json) · [Scope](gates/scope_registry.json) · [Q with acceptance](gates/human_decisions.json) · [PoC Acceptance criterion](gates/poc_exit.json) · [acceptance criteria](acceptance.json) · [machine rules](policy.json) · [Change Impact](impact.json) · [Requirement Traceability](trace.json) · [Change Log](manifest.json)
""".encode()
    previous = {"revision": prior["revision"], "candidate_sha256": PRIOR_PIN, "manifest_sha256": PRIOR_MANIFEST}
    subject = {"revision": REVISION, "previous": previous, "files": {p: sha256(raw).hexdigest() for p, raw in sorted(out.items())}}
    out["manifest.json"] = encoded(dict(schema=prior["schema"], status="CANDIDATE_FOR_INDEPENDENT_REVIEW",
                                        **subject, candidate_sha256=pin(subject)))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    files = generate()
    for name, raw in files.items():
        path = OUTPUT / name
        if not args.verify and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(raw)
        if not path.is_file() or path.read_bytes() != raw:
            raise SystemExit("Missing or changed candidate member: " + name)
    print(json.loads(files["manifest.json"])["candidate_sha256"])
