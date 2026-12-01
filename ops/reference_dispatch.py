"""Evaluate the revised reference-product DAG against bound, independently reviewed evidence."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from graphlib import TopologicalSorter
from hashlib import sha256
import json
import io
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
from check_confirmation import decode
from project_dispatch import DEST, frozen
from project_scope_registration import case_writer

ROOT = OPS.parent
REV = ROOT / "baseline-revisions/CR-F2-004"
RUN = ROOT / "evidence/reference-revision/20261130"
QUEUE = RUN / "dispatch"
ACTIVE = ROOT / "evidence/baselines/current-revision.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def ref(path):
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": sha256(path.read_bytes()).hexdigest()}


def content(entry, base=ROOT):
    path = (base / entry["path"]).resolve()
    require(path.is_relative_to(base) and path.is_file(), "Evidence path outside the selected root or missing")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == entry["sha256"], "Evidence digest mismatch: " + entry["path"])
    return raw


def read(entry):
    return decode(content(entry))


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(data)
        tmp = Path(stream.name)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def active():
    if not ACTIVE.exists():
        return False
    a = decode(ACTIVE.read_bytes())
    require(a["revision"] in {"CR-F2-004","CR-F2-005"} and a["status"] in {"ACTIVE", "ROLLED_BACK"}, "Unknown baseline selection")
    if a["status"] == "ROLLED_BACK":
        withdrawal = read(a["withdrawal"])
        original = read(a["activation"])
        require(original["status"] == "ACTIVE" and original["revision"] == a["revision"]
                and withdrawal["activation"] == a["activation"] and withdrawal["decision"] == "WITHDRAW"
                and withdrawal["candidate_sha256"] == original["candidate_sha256"]
                and withdrawal["authority_id"].strip() and withdrawal["reason"].strip(),
                "Withdrawal does not identify the activated change")
        content(withdrawal["source"])
        issued = datetime.fromisoformat(withdrawal["issued_at"])
        require(datetime.fromisoformat(original["effective_at"]) <= issued <= datetime.now(timezone.utc),
                "Invalid withdrawal time")
        return a["revision"] == "CR-F2-005"
    return True


def system_selected():
    if not ACTIVE.exists():
        return False
    selected = decode(ACTIVE.read_bytes())
    return selected["revision"] == "CR-F2-005" and selected["status"] == "ACTIVE"


def basis():
    a = decode(ACTIVE.read_bytes())
    require(active(), "Reference revision is inactive")
    if a["revision"] == "CR-F2-005":
        activated = read(a["activation"]) if a["status"] == "ROLLED_BACK" else a
        a = read(activated["previous_activation"])
        require(a["revision"] == "CR-F2-004" and a["status"] == "ACTIVE", "Wrong reference predecessor")
    owner = read(a["owner"])
    content(owner["source"])
    manifest = read(a["manifest"])
    digest = manifest["candidate_sha256"]
    require(fingerprint({k:manifest[k] for k in ("revision","previous","files")}) == digest,
            "Manifest contents differ from the approved change")
    require(a["manifest"]["path"] == (REV/"manifest.json").relative_to(ROOT).as_posix()
            and a["candidate_sha256"] == digest and manifest["revision"] == a["revision"], "Wrong baseline release")
    for name, pin in manifest["files"].items():
        content({"path": name, "sha256": pin}, REV)
    review = read(a["independent_review"])
    require(review["candidate_sha256"] == digest and review["status"] == "ACCEPTED"
            and review["reviewer"] != review["producer"]
            and a["owner"] == review["owner_direction"], "Baseline change review does not cover this object")
    now = datetime.now(timezone.utc)
    dates = [datetime.fromisoformat(v.replace("Z","+00:00")) for v in
             (owner["received_at"], review["reviewed_at"], a["effective_at"])]
    require(all(x.tzinfo for x in dates) and dates[0] <= dates[1] <= dates[2] <= now, "Invalid activation sequence")
    return a, owner


def old_scope(owner, as_of=None):
    api, old, order, dag, _ = frozen()
    registry = read(owner["prior_registry"])
    require(registry["dag_sha256"] == dag, "Incorrect predecessor DAG")
    states = api["evaluate"](old, order, registry["records"], registry["binding"], DEST,
                             as_of or datetime.fromisoformat(owner["received_at"]))
    return states, registry["records"]


def requirements(node):
    """Return stable addresses of the acceptance obligations in this version of the card."""
    detail = node["detail"]
    labels = []
    for key in ("acceptance", "criteria", "predicates", "evidence_thresholds", "assertions", "evidence_gate"):
        values = detail.get(key)
        if values:
            labels.extend([key + "/" + str(i) for i in range(len(values))] if isinstance(values,list) else [key])
    return labels or ["detail"]


def qualification_window(scope, authority):
    require(isinstance(scope,dict), "Qualification scope missing")
    if "window" in scope:
        window = scope["window"]
        require("valid_from" not in scope and "valid_until" not in scope and isinstance(window,dict)
                and set(window) == {"until"}, "Ambiguous or incomplete qualification window")
        signed = read(authority["original"])
        require(signed.get("scope") == scope, "Signed qualification uses a different window")
        bounds = (signed.get("at"),window["until"])
    else:
        bounds = (scope.get("valid_from"),scope.get("valid_until"))
    require(all(isinstance(v,str) and v.strip() for v in bounds), "Incomplete qualification window")
    start, end = (datetime.fromisoformat(v) for v in bounds)
    require(start.tzinfo and end.tzinfo and start < end, "Invalid qualification window")
    return start, end


def evidence_record(row, key, candidate, node, upstream):
    require(row["node"] == key and row["baseline"] == candidate and row["criterion_sha256"] == fingerprint(node),
            "Stale decision or revised criterion: " + key)
    require(row["upstream"] == upstream, "Upstream receipt changed: " + key)
    subject = read(row["subject"])
    opinion = read(row["review"])
    proof = opinion["nodes"][key]
    now = datetime.now(timezone.utc)
    checked = datetime.fromisoformat(opinion["reviewed_at"].replace("Z","+00:00"))
    require(checked.tzinfo is not None and checked <= now, "Invalid independent review date")
    require(proof["subject"] == row["subject"] and proof["criterion_sha256"] == row["criterion_sha256"]
            and opinion["baseline"] == candidate and opinion["reviewer"] != subject["producer"]
            and opinion["reviewer"].strip() and subject["producer"].strip(), "Unbound independent review: " + key)
    require(proof["disposition"] in {"ACCEPTED", "REWORK", "INCONCLUSIVE"}
            and set(proof["requirements"]) == set(requirements(node)), "Missing criterion findings: " + key)
    for material in proof["evidence"]:
        content(material)
    require(proof["evidence"], "Missing execution evidence: " + key)
    for label, finding in proof["requirements"].items():
        require(finding["status"] in {"PASS","FAIL","PARTIAL"} and finding["finding"].strip()
                and finding["evidence"] in proof["evidence"], "Untraceable criterion: " + key + "/" + label)
        require(proof["disposition"] != "ACCEPTED" or finding["status"] == "PASS", "Open criterion: " + key)
    require(subject["environment"] == "ISOLATED_REFERENCE" and subject["candidate"] and
            subject["dataset_manifest"] and subject["operations"], "Incomplete reference object: " + key)
    content(subject["candidate"])
    content(subject["dataset_manifest"])
    origin = subject["data_origin"]
    require(origin in {"SYNTHETIC", "LICENSED_PUBLIC"}, "Invalid reference data origin")
    if origin == "LICENSED_PUBLIC":
        license_record = read(subject["license"])
        require(license_record["allowed_use"] and license_record["dataset_version"]
                and license_record["source"], "Missing public data rights")
        content(license_record["license_text"])
        require(license_record["dataset_manifest"] == subject["dataset_manifest"], "License covers a different dataset")
    if proof["disposition"] == "ACCEPTED" and (node["kind"] == "signature" or key.startswith("SIGN-AC")):
        decision = read(row["authority"])
        require(decision["node"] == key and decision["subject"] == row["subject"]
                and decision["baseline"] == candidate and decision["decision"] == "APPROVE"
                and decision["role"] == node["role"] and decision["authority_id"].strip(), "Missing scoped authority: " + key)
        content(decision["original"])
        require(decision["authority_id"] != opinion["reviewer"], "Approval and independent review must be separate")
        verified = read(proof["authority_verification"])
        require(proof["authority_verification"] in proof["evidence"] and verified["authority"] == row["authority"]
                and verified["node"] == key and verified["subject"] == row["subject"]
                and verified["role"] == node["role"] and verified["reviewer"] == opinion["reviewer"]
                and verified["verdict"] == "MATCH" and verified["responsibilities"],
                "Independent authority and role match missing: " + key)
        for responsibility in verified["responsibilities"]:
            require(responsibility["identity"].strip() and responsibility["role"].strip()
                    and responsibility["finding"].strip(), "Unsigned responsibility: " + key)
            content(responsibility["source"])
        validity = decision.get("scope")
        if key.startswith("QUAL-"):
            require(validity == subject.get("scope"), "Qualification scope differs from the reviewed subject")
            start, end = qualification_window(validity,decision)
            if not start <= now < end:
                return "QUALIFICATION_OUTSIDE_WINDOW"
        if "PERMISSION" in node["level"]:
            grant = decision["grant"]
            require(all(grant.get(k) for k in ("environment","tenant","account","operation","candidate","oracle","limits","revoke")),
                    "Reference permission lacks an exact scope")
            content(grant["candidate"])
            content(grant["oracle"])
            start, end = (datetime.fromisoformat(grant[k].replace("Z","+00:00")) for k in ("from","until"))
            require(start.tzinfo and end.tzinfo and start < end, "Invalid permission window")
            if now < start:
                return "SCHEDULED_PERMISSION"
            if now >= end:
                return "INACTIVE_PERMISSION"
    return proof["disposition"]


def verify_test_scope(key, row, node, nodes, retained, assessments, proof):
    """Match an accepted execution to its target and both observations of the permit window."""
    for dep in node["deps"]:
        if nodes[dep]["level"] not in {"F4_TEST_PERMISSION", "F3_TEST_PERMISSION", "I_TEST_PERMISSION", "D_TEST_PERMISSION"} or nodes[dep]["kind"] != "signature":
            continue
        subject = read(row["subject"])
        observations = read(subject["execution_permit"])
        require(subject["execution_permit"] in proof["evidence"], "Review omitted permit readback: " + key)
        if dep in assessments:
            grant = read(assessments[dep]["row"]["authority"])["grant"]
            require(grant["candidate"] == subject["candidate"], "Execution candidate outside grant: " + key)
            require(all(observations.get(k) == grant[k] for k in ("environment","tenant","account","operation","oracle")),
                    "Execution did not match the granted operation or oracle: " + key)
            require(scope_contains(grant["operation"], subject["operations"]), "Subject operations exceed grant: " + key)
            for cap, count in observations.get("consumption",{}).items():
                require(cap in grant["limits"] and type(count) in (float,int)
                        and scope_contains(grant["limits"][cap],count), "Recorded usage exceeds grant: " + key)
            window = [grant["from"],grant["until"]]
            released = datetime.fromisoformat(read(assessments[dep]["row"]["review"])["reviewed_at"])
        else:
            old = retained[dep]
            target = read(old["original_evidence"]["subject"])
            require(old["original_evidence"]["subject"] == subject["candidate"] and target["node_id"] == dep,
                    "Historical permit covers a different candidate: " + key)
            bound = old["bound_objects"][0]
            window = [bound["window_start"], bound["window_end"]]
            released = datetime.fromisoformat(old["issued_at"])
            for step in ("start","finish"):
                observed = observations[step]
                require(observed["product_subjects"] == target["product_subjects"]
                        and observed["authority"]["sha256"] == old["original_evidence"]["authority"]["sha256"]
                        and observed["window"] == window, "Historical test product or permission changed: " + key)
        instants = []
        for step in ("start","finish"):
            observed = observations[step]
            require(observed["node_id"] == key and observed["permit"] == dep
                    and observed["target_sha256"] == subject["candidate"]["sha256"], "Unbound execution readback: " + key)
            instants.append(datetime.fromisoformat(observed["checked_at"]))
            if dep in assessments:
                witness = read(observed["central_ledger"])
                permit = witness["nodes"][dep]
                pin = row["upstream"][dep]
                run_state = witness["nodes"][key]
                require(witness["baseline"] == row["baseline"] and observed["receipt"] == pin
                        and observed.get("subject", assessments[dep]["row"]["subject"]) == assessments[dep]["row"]["subject"]
                        and not run_state["waiting_on"] and run_state["state"] in
                        {"READY","INCONCLUSIVE","REWORK","REVIEW_CHANGED_DEPENDENCY","ACCEPTED","ACCEPTED_PRIOR_SCOPE"}
                        and
                        (permit.get("receipt") == pin or permit.get("grants",{}).get(pin,{}).get("state")=="ACCEPTED"),
                        "Selected grant absent from the contemporaneous ledger: " + key)
            else:
                registry = decode(content(observed["registry"], DEST))
                hold = registry["records"][dep]
                require(hold["node_id"] == dep and hold["status"] == "ACCEPTED"
                        and hold["subject_sha256"] == subject["candidate"]["sha256"]
                        and datetime.fromisoformat(hold["issued_at"]) <= instants[-1]
                        and (not hold.get("expires_at") or instants[-1] < datetime.fromisoformat(hold["expires_at"])),
                        "Historical registry does not confirm the target: " + key)
        require(max(released,datetime.fromisoformat(window[0])) <= instants[0] <= instants[1] < datetime.fromisoformat(window[1])
                and instants[1] <= datetime.fromisoformat(read(row["review"])["reviewed_at"]), "Test outside granted window: " + key)


def scope_contains(parent, child):
    if isinstance(child,dict):
        return isinstance(parent,dict) and all(k in parent and scope_contains(parent[k],v) for k,v in child.items())
    if isinstance(child,list):
        return isinstance(parent,list) and all(v in parent for v in child)
    if type(child) in (float,int):
        return type(parent) in (float,int) and 0 <= child <= parent
    return parent == child


def check_subgrant(row, nodes, selected):
    if nodes[row["node"]]["kind"] != "signature" or "PERMISSION" not in nodes[row["node"]]["level"]:
        return
    for dep in row["upstream"]:
        if not dep.startswith("ENTRY-I-"):
            continue
        require(dep in selected and fingerprint(selected[dep]["row"])==row["upstream"][dep],
                "Nested reference permission needs an exact object-bound parent: " + dep)
        parent = read(selected[dep]["row"]["authority"])["grant"]
        child = read(row["authority"])["grant"]
        require(all(parent[k]==child[k] for k in ("environment","candidate","oracle"))
                and all(scope_contains(parent[k],child[k]) for k in ("tenant","account","operation","limits"))
                and parent["limits"].keys() <= child["limits"].keys()
                and datetime.fromisoformat(parent["from"]) <= datetime.fromisoformat(child["from"])
                and datetime.fromisoformat(child["until"]) <= datetime.fromisoformat(parent["until"]),
                "Nested permission exceeds the selected reference grant: " + row["node"])


def select_grants(row, parents, results, grant_rows, assessments, allow_historical):
    bound = dict(parents)
    selected = dict(assessments)
    for dep in parents:
        requested = row["upstream"].get(dep)
        choice = (results[dep].get("grants",{}).get(requested) or
                  results[dep].get("assessed_scopes",{}).get(requested))
        if choice and (choice["state"] == "ACCEPTED" or allow_historical):
            bound[dep] = requested
            if requested in grant_rows:
                selected[dep] = {"row":grant_rows[requested]}
    return bound, selected


def witnessed_check(row, ledger):
    child = ledger["nodes"][row["node"]]
    if (ledger["baseline"] != row["baseline"] or child.get("receipt") != fingerprint(row)
            or child["state"] != "ACCEPTED" or child.get("subject") != row["subject"] or child.get("review") != row["review"]):
        return False
    for dep, receipt in row["upstream"].items():
        parent = ledger["nodes"][dep]
        scoped = parent.get("assessed_scopes", {}).get(receipt)
        if not ((parent.get("receipt") == receipt and parent["state"] in {"ACCEPTED","ACCEPTED_PRIOR_SCOPE"})
                or (scoped and scoped["state"] == "ACCEPTED")):
            return False
    return True


def historical_check(row, parents, results, batches):
    """Recover a completed technical conclusion without reviving the qualification."""
    key, pin = row["node"], fingerprint(row)
    if not key.startswith("CHECK-P") or not any(
        dep.startswith("QUAL-I-") and parents.get(dep) != receipt
        for dep, receipt in row["upstream"].items()
    ):
        return None
    committed = [r for b in batches for r in b["rows"]]
    if not any(r == row for r in committed):
        return None
    signed_rows = {fingerprint(r):r for r in committed if r["node"].startswith("QUAL-I-")}
    checked = datetime.fromisoformat(read(row["review"])["reviewed_at"])
    intervals = []
    for dep, receipt in row["upstream"].items():
        state = results[dep]
        alternate = state.get("assessed_scopes", {}).get(receipt)
        if parents.get(dep) != receipt:
            expired = (alternate and alternate["state"] == "QUALIFICATION_OUTSIDE_WINDOW") or (
                state["state"] == "QUALIFICATION_OUTSIDE_WINDOW" and state.get("historical_receipt") == receipt)
            if not dep.startswith("QUAL-I-") or not expired:
                return None
        if dep.startswith("QUAL-I-"):
            if receipt not in signed_rows:
                return None
            authority = read(signed_rows[receipt]["authority"])
            intervals.append(qualification_window(authority["scope"], authority))
    if not intervals or not all(start <= checked < end for start, end in intervals):
        return None

    def observations():
        enrollment = QUEUE / "check-enrollments" / (pin + ".json")
        if enrollment.is_file():
            witness = decode(enrollment.read_bytes())
            require(witness["receipt"] == pin, "Wrong CHECK enrollment")
            yield witness
        # Older journals predate per-CHECK enrollment receipts. Native trial
        # readbacks bind the ledger they actually observed to a UTC instant.
        for prior in reversed(committed):
            trial = prior["node"]
            if not trial.startswith("TRIAL-I-") or read(prior["review"])["nodes"][trial]["disposition"] != "ACCEPTED":
                continue
            subject = read(prior["subject"])
            if "execution_permit" not in subject:
                continue
            permit = read(subject["execution_permit"])
            for phase in ("start", "finish"):
                point = permit.get(phase, {})
                parent = trial.replace("TRIAL-", "ENTRY-", 1)
                if (point.get("central_ledger") and point.get("checked_at") and point.get("node_id") == trial
                        and point.get("permit") == parent and point.get("receipt") == prior["upstream"].get(parent)):
                    yield {"at":point["checked_at"], "ledger":point["central_ledger"],
                           "execution_permit":subject["execution_permit"], "phase":phase, "trial_receipt":fingerprint(prior)}

    for witness in observations():
        when = datetime.fromisoformat(witness["at"])
        if when < checked or not all(start <= when < end for start, end in intervals):
            continue
        link = witness["ledger"]
        expected = (QUEUE / ("ledger-" + link["sha256"] + ".json")).relative_to(ROOT).as_posix()
        if link["path"] != expected:
            continue
        if witnessed_check(row, read(link)):
            return witness
    return None


def completed_pilot(row, assessments, results, batches):
    """Keep an enrolled pilot's result available for sign-off after its local qualifications expire."""
    receipt = fingerprint(row)
    if not any(row in batch["rows"] for batch in batches):
        return None
    witness = QUEUE/"run-completions"/(receipt+".json")
    if not witness.is_file():
        return None
    origin = decode(witness.read_bytes())
    link = origin["ledger"]
    expected = (QUEUE/("ledger-"+link["sha256"]+".json")).relative_to(ROOT).as_posix()
    require(origin["receipt"] == receipt and link["path"] == expected, "Invalid pilot completion witness")
    ledger = read(link)
    for key in ("F3-SLICE", "ENTRY-F3", "RUN-F3"):
        if key not in assessments or not witnessed_check(assessments[key]["row"], ledger):
            return None
    # The current journals must still identify the same objects. A replaced or withdrawn
    # qualification cannot be consumed simply because an earlier ledger once accepted it.
    for dep, pin in assessments["F3-SLICE"]["row"]["upstream"].items():
        parent = results[dep]
        if parent.get("receipt") == pin:
            continue
        scoped = parent.get("assessed_scopes",{}).get(pin)
        if not dep.startswith("QUAL-I-") or not (
                (scoped and scoped["state"] in {"ACCEPTED","QUALIFICATION_OUTSIDE_WINDOW"}) or
                (parent["state"] == "QUALIFICATION_OUTSIDE_WINDOW" and parent.get("historical_receipt") == pin)):
            return None
    return link


def evaluate(extra=None):
    a, owner = basis()
    prior, records = old_scope(owner, datetime.fromisoformat(a["effective_at"]))
    nodes = {r["id"]: r for r in decode((REV / "dispatch/dag.json").read_bytes())["nodes"]}
    require(nodes.keys() == prior.keys(), "Reference DAG population changed")
    scheme = a["candidate_sha256"]
    assessments = {}
    parallel_grants = {}
    additional_scopes = {}
    grant_rows = {}
    batches = []
    for i,file in enumerate(sorted((QUEUE/"decisions").glob("*.json")),1):
        raw = file.read_bytes()
        require(file.name == f"{i:06}-{sha256(raw).hexdigest()}.json", "Changed or missing historical decision")
        batches.append(decode(raw))
    for batch in batches + ([extra] if extra else []):
        require(batch["baseline"] == scheme and batch["rows"], "Empty or stale assessment batch")
        for row in batch["rows"]:
            key = row["node"]
            digest = fingerprint(row)
            if row.get("additional_scope"):
                require(key in assessments and key.startswith(("TRIAL-I-","QUAL-I-")) and
                        nodes[key]["revision_policy"]!="site_release" and not row.get("additional_grant"),
                        "Additional assessment needs an existing scoped interface")
                existing_scopes = additional_scopes.setdefault(key,{})
                previous_scope = row.get("supersedes")
                if previous_scope:
                    require(previous_scope in existing_scopes,"Unknown replaced interface assessment")
                    del existing_scopes[previous_scope]
                require(digest not in existing_scopes and
                        all(r["subject"]!=row["subject"] for r in [assessments[key]["row"],*existing_scopes.values()]),
                        "Duplicate scoped assessment")
                existing_scopes[digest] = row
                continue
            if row.get("additional_grant"):
                require(key in nodes and nodes[key]["kind"]=="signature" and "PERMISSION" in nodes[key]["level"]
                        and not row.get("supersedes") and digest not in grant_rows,
                        "Duplicate or inapplicable additional permit")
                parallel_grants.setdefault(key,[]).append(row)
                grant_rows[digest] = row
                continue
            require(key in nodes and (assessments.get(key) or {}).get("digest") == row.get("supersedes"),
                    "Conflicting assessment: " + key)
            assessments[key] = {"row": row, "digest": digest}
            if "authority" in row:
                grant_rows[digest] = row
    reuse = read(a["reuse"])
    require(reuse["baseline"] == scheme and reuse["registry"] == owner["prior_registry"]
            and reuse["reviewer"] != reuse["producer"] and reuse["reviewer"].strip(), "Incorrect migration review")
    require(reuse["rows"].keys() <= nodes.keys(), "Unknown migration node")
    preparation_path = RUN / "admission/reference-admission.json"
    preparation = decode(preparation_path.read_bytes())
    require(preparation["baseline"] == scheme, "Admission inventory belongs to another baseline")
    applications = {k:f for k,f in preparation["rows"].items() if k in nodes and "application" in f}
    prerequisites = {k:[g["node"] for g in f.get("gaps",[]) if g.get("node")] for k,f in applications.items()}
    # Candidate tests can only claim reviewed components. Keep these subject checks
    # distinct from the signed DAG's direct edges in the published evidence.
    order = TopologicalSorter({k: v["deps"] + prerequisites.get(k,[]) for k,v in nodes.items()})
    results = {}
    for key in order.static_order():
        node = nodes[key]
        retained = reuse["rows"].get(key)
        reviewed_test = key in assessments and (node["kind"] == "test" or "execution_permit" in read(assessments[key]["row"]["subject"]))
        enrolled_permission = (key in assessments or key in parallel_grants) and node["kind"]=="signature" and "PERMISSION" in node["level"]
        defaults = {p: results[p].get("receipt") or
                   (results[p].get("historical_receipt") if retained or reviewed_test or enrolled_permission else None)
                   for p in node["deps"]}
        parents, selected = defaults, assessments
        if key in assessments:
            parents, selected = select_grants(assessments[key]["row"],defaults,results,grant_rows,
                                               assessments,reviewed_test or enrolled_permission)
        historic = None
        completion = None
        if key == "RUN-F3" and key in assessments and parents.get("ENTRY-F3") is None:
            row = assessments[key]["row"]
            completion = completed_pilot(row,assessments,results,batches)
            if completion:
                parents = row["upstream"]
        if node["kind"] == "assessment" and key in assessments:
            row = assessments[key]["row"]
            historic = historical_check(row, parents, results, batches)
            if historic is not None:
                parents = row["upstream"]
        waiting = [p for p, pin in parents.items() if pin is None]
        item = {"kind": node["kind"], "level": node["level"], "waiting_on": waiting}
        previous = prior[key]
        checks = {p:results[p].get("receipt") for p in prerequisites.get(key,[])}
        if node["revision_policy"] == "site_release":
            item["state"] = "DEFERRED_SITE"
        elif waiting:
            item["state"] = "WAIT_DEPENDENCIES"
        elif any(pin is None for pin in checks.values()):
            item["state"] = "WAIT_CANDIDATE_REVIEW"
        elif key in assessments:
            new = assessments[key]
            row = new["row"]
            if row["upstream"] != parents or (checks and row.get("candidate_receipts") != checks):
                item.update(state="REVIEW_CHANGED_DEPENDENCY", subject=row["subject"])
            else:
                outcome = evidence_record(row, key, scheme, node, parents)
                if outcome in {"ACCEPTED","SCHEDULED_PERMISSION","INACTIVE_PERMISSION"}:
                    check_subgrant(row,nodes,selected)
                if node["kind"] != "signature" and (outcome == "ACCEPTED" or "execution_permit" in read(row["subject"])):
                    verify_test_scope(key, row, node, nodes, reuse["rows"], selected, read(row["review"])["nodes"][key])
                item.update(state=outcome, subject=row["subject"], review=row["review"])
                if outcome == "ACCEPTED":
                    item["receipt"] = new["digest"]
                    if completion:
                        item["completed_run_ledger"] = completion
                    if historic:
                        item["historical_qualification_observation"] = historic
                elif outcome in {"INACTIVE_PERMISSION","QUALIFICATION_OUTSIDE_WINDOW"}:
                    item["historical_receipt"] = new["digest"]
        elif retained and previous["status"] == "ACCEPTED":
            require(retained["predecessor_receipt"] == previous["receipt_digest"]
                    and retained["criterion_sha256"] == fingerprint(node), "Stale reuse: " + key)
            if key in records:
                item["previous_subject_sha256"] = records[key]["subject_sha256"]
            item.update(state="ACCEPTED_PRIOR_SCOPE", scope=retained["scope"],
                        receipt=fingerprint([scheme,key,retained,parents]))
            until = retained.get("expires_at")
            if "PERMISSION" in node["level"] and until and datetime.fromisoformat(until) <= datetime.now(timezone.utc):
                item.update(state="INACTIVE_PERMISSION",historical_receipt=item.pop("receipt"))
        elif node["kind"] == "signature" or key.startswith("SIGN-AC"):
            item["state"] = "SCOPED_DECISION_REQUIRED"
        else:
            item["state"] = "READY"
        if key in parallel_grants and not waiting and not any(pin is None for pin in checks.values()):
            require(node["revision_policy"] != "site_release", "Site permissions remain deferred")
            scopes = {}
            primary = item.get("receipt") or item.get("historical_receipt")
            if primary:
                scopes[primary] = {k:v for k,v in item.items() if k in {"subject","review","state","previous_subject_sha256"}}
                if item["state"] == "ACCEPTED_PRIOR_SCOPE":
                    scopes[primary]["state"] = "ACCEPTED"
            for row in parallel_grants[key]:
                require(not checks or row.get("candidate_receipts")==checks,"Changed candidate for additional permit")
                additional, selected_extra = select_grants(row,defaults,results,grant_rows,assessments,True)
                outcome = evidence_record(row,key,scheme,node,additional)
                check_subgrant(row,nodes,selected_extra)
                require(outcome in {"ACCEPTED","SCHEDULED_PERMISSION","INACTIVE_PERMISSION"}, "Additional permit lacks a positive decision")
                pin = fingerprint(row)
                scopes[pin] = {"subject":row["subject"],"review":row["review"],"authority":row["authority"],"state":outcome}
                if outcome=="ACCEPTED" and not item.get("receipt"):
                    item.update(state="ACCEPTED",receipt=pin,subject=row["subject"],review=row["review"])
            item["grants"] = scopes
        if key in additional_scopes:
            scopes = {}
            primary = item.get("receipt") or item.get("historical_receipt")
            if primary:
                scopes[primary] = {k:item[k] for k in ("subject","review","state")}
            for pin, row in additional_scopes[key].items():
                is_trial = key.startswith("TRIAL-I-")
                base = {p:results[p].get("receipt") or (results[p].get("historical_receipt") if is_trial else None)
                        for p in node["deps"]}
                bound, chosen = select_grants(row,base,results,grant_rows,assessments,is_trial)
                scoped = {"subject":row["subject"],"review":row["review"]}
                if row["upstream"]!=bound or any(v is None for v in bound.values()):
                    scoped["state"] = "REVIEW_CHANGED_DEPENDENCY"
                else:
                    outcome = evidence_record(row,key,scheme,node,bound)
                    if is_trial:
                        verify_test_scope(key,row,node,nodes,reuse["rows"],chosen,read(row["review"])["nodes"][key])
                    elif outcome=="ACCEPTED":
                        trial = "TRIAL-"+key.removeprefix("QUAL-")
                        reference = results[trial].get("assessed_scopes",{}).get(bound[trial],results[trial])
                        require(read(reference["subject"])["candidate"]==read(row["subject"])["candidate"],
                                "Qualification and selected trial use different objects")
                    scoped["state"] = outcome
                    if outcome=="ACCEPTED" and not item.get("receipt"):
                        item.update(scoped,receipt=pin,waiting_on=[])
                scopes[pin] = scoped
            item["assessed_scopes"] = scopes
        if key in assessments and item["state"] in {"WAIT_DEPENDENCIES","WAIT_CANDIDATE_REVIEW","REVIEW_CHANGED_DEPENDENCY"}:
            previous_review = assessments[key]["row"]
            item["historical_assessment"] = {k:previous_review[k] for k in ("subject","review","upstream")}
        results[key] = item
    for key,form in applications.items():
        if results[key]["state"] not in {"SCOPED_DECISION_REQUIRED","WAIT_CANDIDATE_REVIEW"}:
            continue
        require(form["criterion_sha256"] == fingerprint(nodes[key]), "Stale admission application: " + key)
        content(form["application"])
        item = results[key]
        item["application"] = form["application"]
        item["unresolved_candidate_nodes"] = [p for p in prerequisites[key] if not results[p].get("receipt")]
        item["remaining_predicates"] = [g["code"] for g in form.get("gaps",[]) if not g.get("node")]
    material_path = RUN/"f4-task-material.json"
    if material_path.is_file():
        material = ref(material_path)
        supplemental = read(material)
        require(supplemental["baseline"] == scheme, "Stale F4 technical material")
        for key,row in supplemental["rows"].items():
            require(row["criteria"]==fingerprint(nodes[key]), "Technical material uses a different test")
            results[key]["technical_material"] = material
    waiting_material = []
    for path in sorted((QUEUE/"owner-decisions").glob("*.json")):
        assessment = decode(path.read_bytes())
        review = read(assessment)
        response = read(review["owner_original"])
        snapshot = read(review["ledger_at_export"])
        require(assessment["sha256"]+".json" == path.name and review["baseline"] == scheme == response["baseline"]
                and snapshot["baseline"] == scheme and response["ledger"] == review["ledger_at_export"]["sha256"],
                "Owner decision and review must name the same exported ledger")
        for key, finding in review["nodes"].items():
            require(key in snapshot["decisions"] and finding["source"] == snapshot["nodes"][key].get("application")
                    and finding["owner_decision"] == response["items"][key]
                    and finding["owner_decision"] == "Agreed", "Unmatched evaluation scope decision")
            if results[key]["state"] == "SCOPED_DECISION_REQUIRED" and results[key].get("application") == finding["source"]:
                results[key]["owner_decision"] = dict(response=review["owner_original"],assessment=assessment,
                                                       project_approval="APPROVED",status="AWAITING_MATERIAL")
                waiting_material.append(key)
    cards = {r["id"] for r in decode((REV/"tasks/session_cards.json").read_bytes())["tasks"]}
    return {"revision": a["revision"], "baseline": scheme, "nodes": results,
            "counts": dict(Counter(v["state"] for v in results.values())),
            "card_counts": dict(Counter(results[k]["state"] for k in sorted(cards))),
            "ready": [k for k,v in results.items() if v["state"] in {"READY","REVIEW_CHANGED_DEPENDENCY"}],
            "decisions": [k for k,v in results.items() if v["state"] == "SCOPED_DECISION_REQUIRED" and k not in waiting_material],
            "awaiting_materials": sorted(set(waiting_material))}


def card_table(current):
    cards = decode((REV / "tasks/session_cards.json").read_bytes())["tasks"]
    predecessor = read(basis()[1]["technical_ledger"])
    history = {c["card"]: c for c in predecessor["cards"]}
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(("Task card","Task","Current status","Missing direct dependencies","Acceptance and inspection standards for this edition","Current evidence","Existing materials subject to re-evaluation","Receipt"))
    for c in cards:
        key = c["id"]
        row = current["nodes"][key]
        material = [entry["path"] for k in history[key]["evidence_groups"] for entry in predecessor["evidence_groups"].get(k,[])]
        writer.writerow((key,c["title"],row["state"]," | ".join(row["waiting_on"]),
                         " | ".join(c["acceptance"])," | ".join(row[k]["path"] for k in ("subject","review","technical_material") if k in row),
                         " | ".join(dict.fromkeys(history[key]["receipt_paths"] + material)),row.get("receipt","")))
    return output.getvalue().encode("utf-8-sig")


def enroll_checks(rows, current):
    """Persist evidence of an in-window CHECK registration before committing its batch."""
    checks = [r for r in rows if r["node"].startswith("CHECK-P")
              and current["nodes"][r["node"]]["state"] == "ACCEPTED"
              and any(k.startswith("QUAL-I-") for k in r["upstream"])]
    if not checks:
        return
    originals = {fingerprint(r):r for f in sorted((QUEUE/"decisions").glob("*.json"))
                 for r in decode(f.read_bytes())["rows"] if r["node"].startswith("QUAL-I-")}
    originals.update({fingerprint(r):r for r in rows if r["node"].startswith("QUAL-I-")})
    at = datetime.now(timezone.utc)
    data = encoded(current)
    ledger = QUEUE / ("ledger-" + sha256(data).hexdigest() + ".json")
    if not ledger.exists():
        atomic(ledger, data)
    require(ledger.read_bytes() == data, "Conflicting CHECK registration ledger")
    for row in checks:
        require(witnessed_check(row,current), "No exact accepted CHECK and live parents at registration")
        reviewed = datetime.fromisoformat(read(row["review"])["reviewed_at"])
        for key, pin in row["upstream"].items():
            if key.startswith("QUAL-I-"):
                require(pin in originals, "No scoped qualification at CHECK registration")
                auth = read(originals[pin]["authority"])
                start, end = qualification_window(auth["scope"], auth)
                require(start <= reviewed <= at < end, "CHECK reviewed or registered outside the qualification window")
        receipt = fingerprint(row)
        target = QUEUE / "check-enrollments" / (receipt + ".json")
        atomic(target, encoded({"at":at.isoformat(), "receipt":receipt, "ledger":ref(ledger)}))


def run(*, refresh=False, node=None, queue=False, record=None):
    if system_selected():
        from system_dispatch import run as system_run
        return system_run(refresh=refresh,node=node,queue=queue,record=record)
    with case_writer(QUEUE):
        if record:
            raw = record.read_bytes()
            batch = decode(raw)
            existing = list((QUEUE/"decisions").glob("*-" + sha256(raw).hexdigest() + ".json"))
            current = evaluate() if existing else evaluate(extra=batch)
            for row in batch["rows"]:
                result = current["nodes"][row["node"]]
                if row.get("additional_grant"):
                    result = result.get("grants",{}).get(fingerprint(row),{})
                    require(result, "Additional permit prerequisites unavailable")
                if row.get("additional_scope"):
                    result = result.get("assessed_scopes",{}).get(fingerprint(row),{})
                    require(result,"Additional assessment prerequisites unavailable")
                require(result["state"] in {"ACCEPTED","REWORK","INCONCLUSIVE","INACTIVE_PERMISSION","SCHEDULED_PERMISSION","QUALIFICATION_OUTSIDE_WINDOW"}
                        and result["subject"] == row["subject"], "Current prerequisites or object differ: " + row["node"])
                require(existing or result["state"] not in {"INACTIVE_PERMISSION","QUALIFICATION_OUTSIDE_WINDOW"},
                        "Cannot issue an expired permission or qualification")
            if not existing:
                enroll_checks(batch["rows"], current)
                for row in batch["rows"]:
                    if row["node"] == "RUN-F3" and current["nodes"]["RUN-F3"]["state"] == "ACCEPTED":
                        require(witnessed_check(row,current), "New pilot completion needs its exact accepted entry")
                        receipt = fingerprint(row)
                        raw_ledger = encoded(current)
                        ledger = QUEUE/("ledger-"+sha256(raw_ledger).hexdigest()+".json")
                        if not ledger.exists():
                            atomic(ledger,raw_ledger)
                        require(ledger.read_bytes() == raw_ledger, "Conflicting pilot completion ledger")
                        atomic(QUEUE/"run-completions"/(receipt+".json"),
                               encoded({"receipt":receipt,"ledger":ref(ledger)}))
                number = len(list((QUEUE/"decisions").glob("*.json"))) + 1
                atomic(QUEUE/"decisions"/f"{number:06}-{sha256(raw).hexdigest()}.json", raw)
            refresh = True
        else:
            current = evaluate()
        raw = encoded(current)
        name = sha256(raw).hexdigest()
        path = QUEUE / ("ledger-" + name + ".json")
        pointer = QUEUE / "current.json"
        if refresh:
            if not path.exists():
                atomic(path,raw)
            require(path.read_bytes() == raw, "Corrupt receipt history")
            table = card_table(current)
            table_path = QUEUE / ("tasks-" + sha256(table).hexdigest() + ".tsv")
            if not table_path.exists():
                atomic(table_path, table)
            require(table_path.read_bytes() == table, "Corrupt per-card history")
            atomic(pointer, encoded({"revision":current["revision"],"ledger":ref(path),"tasks":ref(table_path)}))
            from reference_acceptance import build as acceptance_view
            from reference_workbench import render
            atomic(RUN/"system-acceptance.json",encoded(acceptance_view()))
            if (ROOT/"evidence/revised-generic/20261130/f4/f4-readback.json").is_file():
                from reference_summary import write_summary
                write_summary()
            page = render().encode("utf8")
            for name in ("confirmation-workbench.html","central-confirmation-workbench.html"):
                atomic(ROOT/"evidence/admission"/name,page)
        elif pointer.exists():
            saved = decode(pointer.read_bytes())
            require(content(saved["ledger"]) == raw and content(saved["tasks"]) == card_table(current),
                    "Dispatch changed; refresh the reference ledger")
        else:
            raise ValueError("Reference dispatch has not been published")
    if node:
        print(json.dumps(current["nodes"][node],ensure_ascii=False,indent=2))
    else:
        fields = ["revision","baseline","counts","card_counts"]
        if queue:
            fields.extend(["ready","decisions","awaiting_materials"])
        print(json.dumps({k:current[k] for k in fields},ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh",action="store_true")
    parser.add_argument("--verify",action="store_true")
    parser.add_argument("--queue",action="store_true")
    parser.add_argument("--node")
    parser.add_argument("--record",type=Path,help="Register a version-bound independently reviewed receipt batch")
    parser.add_argument("--intake",type=Path,help="Archive an original offline workbench response for verification")
    args = parser.parse_args()
    if args.intake:
        from reference_workbench import intake
        if args.record:
            parser.error("Choose either --intake or --record")
        print(json.dumps(intake(args.intake),ensure_ascii=False))
        raise SystemExit(0)
    run(refresh=args.refresh, node=args.node, queue=args.queue, record=args.record)
