"""Render the active revision's offline workbench from verified local receipts."""
import json
from html import escape
from pathlib import Path
from urllib.parse import quote
from hashlib import sha256

from reference_dispatch import ACTIVE, QUEUE, REV, ROOT, RUN, atomic, content, decode, read, ref, require

PAGE = ROOT / "evidence/admission"
STATES = {"ACCEPTED_PRIOR_SCOPE":"Follow the original trial.","ACCEPTED":"Received for this version","READY":"Executable",
          "SCOPED_DECISION_REQUIRED":"To be decided by name","WAIT_DEPENDENCIES":"Pending dependent","DEFERRED_SITE":"Handled separately for each site",
          "REVIEW_CHANGED_DEPENDENCY":"Reliance on change pending review","REWORK":"To be amended","INCONCLUSIVE":"Lack of materials for determination",
          "INACTIVE_PERMISSION":"Licence expired"}
STATES["WAIT_CANDIDATE_REVIEW"] = "Pending review of candidate components"
STATES["SCHEDULED_PERMISSION"] = "Permission registered, waiting for window"
STATES["QUALIFICATION_OUTSIDE_WINDOW"] = "Qualifications exceeded applicable window"


def intake(path):
    from check_confirmation import MAX_BYTES, MAX_TEXT
    from f4_materials import SECRET
    from project_scope_registration import case_writer
    raw = path.read_bytes()
    require(len(raw) <= MAX_BYTES, "Response too large")
    submitted = decode(raw)
    baseline = decode(ACTIVE.read_bytes())
    pin = submitted["ledger"]
    require(submitted["schema"] == "eaief-reference-response-v1" and submitted["revision"] == baseline["revision"]
            and submitted["baseline"] == baseline["candidate_sha256"] and len(pin)==64
            and all(c in "0123456789abcdef" for c in pin), "Incorrect response binding")
    snapshot = read({"path":(QUEUE/("ledger-"+pin+".json")).relative_to(ROOT).as_posix(),"sha256":pin})
    require(snapshot["baseline"] == submitted["baseline"] and submitted["items"]
            and submitted["items"].keys() <= snapshot["nodes"].keys(), "Unrecognized response item")
    for field in [submitted["author"],*submitted["items"].values()]:
        require(isinstance(field,str) and 0 < len(field.strip()) <= MAX_TEXT and not SECRET.search(field),
                "Invalid response text")
    folder = RUN/"responses"
    with case_writer(folder):
        target = folder/(sha256(raw).hexdigest()+".json")
        if not target.exists():
            atomic(target,raw)
        require(target.read_bytes() == raw, "Changed original response")
    return ref(target)


def link(path, label):
    import os
    target = quote(Path(os.path.relpath(path, PAGE)).as_posix(), safe="/")
    return '<a href="' + target + '">' + escape(label) + '</a>'


def evaluation_supplement(ledger):
    grouped = {}
    for key in ("ENTRY-I-EVALUATION", "S-SCOPE-W12-T04", "S-SCOPE-W12-F21", "S-SCOPE-W12-F22"):
        item = ledger["nodes"][key]
        approval = item.get("owner_decision", {})
        if (approval.get("project_approval") == "APPROVED" and approval.get("status") == "AWAITING_MATERIAL"
                and item["state"] not in {"ACCEPTED", "ACCEPTED_PRIOR_SCOPE"}):
            grouped[key] = approval
    if not grouped:
        return None
    first = next(iter(grouped.values()))
    assessment = read(first["assessment"])
    original = read(first["response"])
    require(ledger["baseline"] == assessment["baseline"] == original["baseline"]
            and assessment["owner_original"] == first["response"], "Evaluation response binding changed")
    previous_scopes = []
    findings = {}
    for key, approval in grouped.items():
        entry = assessment["nodes"][key]
        require(approval["assessment"] == first["assessment"] and approval["response"] == first["response"]
                and entry["owner_decision"] == original["items"][key],
                "Unmatched evaluation approval: " + key)
        gap = entry["qualification"]
        if isinstance(gap, list):
            gap = " ".join(finding["reason"] for finding in gap)
        findings[key] = entry["technical_result"] + " " + gap
        candidate = entry["requested_candidate"]
        window = entry["application_window"]
        scope = {"build": candidate["sha256"], "from": window["from"], "until": window["until"]}
        if scope not in previous_scopes:
            content(candidate)
            content(window["basis"])
            previous_scopes.append(scope)
    thresholds = assessment["thresholds"]
    content(thresholds["source"])
    content(assessment["observations"])
    return {"nodes": list(grouped), "findings": findings, "assessment": first["assessment"]["sha256"],
            "response": first["response"]["sha256"], "thresholds": thresholds["prepopulated"],
            "previous_scopes": previous_scopes, "roles": [entry["role"] for entry in thresholds["signatory_inputs"]],
            "boundaries": thresholds["values_to_supply"], "guidance": assessment["shared_followup"],
            "links": " · ".join(link(ROOT / obj["path"], label) for obj, label in
                    ((first["response"], "Original title of the registered head"), (first["assessment"], "Four review-by-case reviews"),
                     (thresholds["source"], "Original technical parameters and list of duties"), (assessment["observations"], "Technical review")))}


def render():
    from reference_dispatch import basis, system_selected
    if system_selected():
        from system_dispatch import render
        return render()
    active, _ = basis()
    pointer = decode((QUEUE / "current.json").read_bytes())
    ledger = read(pointer["ledger"])
    content(pointer["tasks"])
    assert ledger["baseline"] == active["candidate_sha256"]
    nodes = {n["id"]:n for n in decode((REV / "dispatch/dag.json").read_bytes())["nodes"]}
    admission = decode((RUN / "admission/reference-admission.json").read_bytes())
    assert admission["baseline"] == ledger["baseline"]
    supplement = evaluation_supplement(ledger)
    rows = []
    for key, item in ledger["nodes"].items():
        n = nodes[key]
        a = admission["rows"].get(key,{})
        state = item["state"]
        note = ""
        if "application" in item or state == "SCOPED_DECISION_REQUIRED":
            gaps = [v["reason"] for v in a.get("gaps",[]) if not v.get("node") or v["node"] in item.get("unresolved_candidate_nodes",[])]
            note = ";".join(gaps) or a.get("gap","")
        if item.get("review") and state in {"INCONCLUSIVE","REWORK"}:
            findings = read(item["review"])["nodes"][key]["requirements"].values()
            note = ";".join(f["finding"] for f in findings if f["status"] != "PASS")
        refs = []
        for name, obj in (("Preconditions and proposed operations",item.get("application")), ("Test subject",item.get("subject")), ("Independent opinion",item.get("review")),
                          ("Technical materials verified on this card",item.get("technical_material"))):
            if obj:
                content(obj)
                refs.append(link(ROOT/obj["path"],name))
        if state == "SCOPED_DECISION_REQUIRED":
            for parent in n["deps"]:
                current = ledger["nodes"][parent]
                if current.get("subject") and current.get("review"):
                    refs.append(link(ROOT/current["subject"]["path"],parent+"Test Object"))
                    refs.append(link(ROOT/current["review"]["path"],parent+"Independent opinion"))
            if key in {"ENTRY-I-EVALUATION","S-SCOPE-W12-T04","S-SCOPE-W12-F21","S-SCOPE-W12-F22"}:
                refs.append(link(RUN/"admission/Q06-CR004-BLIND-001/threshold-and-role-intake.json","Ratinger, adjudication, loss community and budget table"))
                refs.append(link(RUN/"admission/Q06-CR004-BLIND-001/commitment.json","48, pre-problem, seal, record-keeping."))
                if key == "ENTRY-I-EVALUATION":
                    note = "Two independent business evaluators, adjudication people and budget holders, with applicable operational losses, non-inefficient communities, budget and dispute management prior to forecasting."
            if key == "F3":
                note = "The product owner and the operator of the pilot project verify the two capabilities of the same example, express rejection, recovery of location and subsequent re-opening of the archive, and fill out the stage of construction of this building."
            if key == "SIGN-AC10":
                note = "Adopts the decision on the construction of the original name project that has been implemented W12-A10 and its individual entry for directness, anomalies and reinstatement."
        if item.get("historical_qualification_observation"):
            proof = item["historical_qualification_observation"]
            refs.append(link(ROOT/proof["ledger"]["path"],"Original independent conclusion within eligibility period"))
        if item.get("historical_assessment"):
            previous = item["historical_assessment"]["review"]
            content(previous)
            refs.append(link(ROOT/previous["path"],"Previous test object and comments"))
        for grant in item.get("grants",{}).values():
            if grant.get("subject") and grant["subject"] != item.get("subject"):
                obj = read(grant["subject"])
                g = obj["grant"]
                refs.append(link(ROOT/grant["subject"]["path"],"_Other Organiser"+g["candidate"]["sha256"][:8]+" · "+STATES[grant["state"]]))
        for result in item.get("assessed_scopes",{}).values():
            if result["subject"] != item.get("subject"):
                target = read(result["subject"])["candidate"]["sha256"][:8]
                refs.append(link(ROOT/result["review"]["path"],"Separate Test Object"+target+" · "+STATES[result["state"]]))
        if key == "SIGN-AC10" and state == "SCOPED_DECISION_REQUIRED":
            note = "P, N and R three records The receipt is complete. This item adopts the individual decision of the liable person to issue the named project version."
        if key == "ENTRY-I-EVALUATION" and state == "SCOPED_DECISION_REQUIRED":
            note = ("Please fill in the duties of two independent business points and one adjudication and the subject of a complaint,"
                    "Attached operations,QA, Prior confirmation of the security and budgetary responsibilities for this collection."
                    "The error release and blocking loss, the non-deficit boundary, the budget, the price version and the applicable window need to be specified."
                    "48 Question is sealed and stored. Threshold candidate and job sheet are shown at the top of the page.")
        shared = bool(supplement and key in supplement["nodes"])
        if shared:
            note = supplement["findings"][key]
        pending = shared or state in {"READY","SCOPED_DECISION_REQUIRED","REWORK","INCONCLUSIVE","REVIEW_CHANGED_DEPENDENCY"}
        rows.append(dict(key=key,title=n["title"],state="Project approval pending additional material" if shared else STATES[state],shared=shared,
                         pending=pending,decision=state=="SCOPED_DECISION_REQUIRED" and not shared,role=n["role"],
                         material=note,waiting=",".join(item["waiting_on"]+item.get("unresolved_candidate_nodes",[])),links=" · ".join(refs)))
    resources = [(REV/"Development and Acceptance Revision.md","Explanation of change"),(ACTIVE,"effective record"),(ROOT / pointer["tasks"]["path"],"160 taskcards"),
                 (ROOT / pointer["ledger"]["path"],"All Nodes and Receipts"),(RUN / "admission/reference-admission.json","Item-by-section information")]
    frontier = sorted((RUN/"admission/frontiers").glob(pointer["ledger"]["sha256"]+"*.json"))
    if frontier:
        resources.append((frontier[-1],"The line-by-line range and blockage of this movement"))
    for name, label in (("execution-and-outstanding-gates.md","Implementation results and to-dos"),("technical-summary.json","Index of technical evidence"),("system-acceptance.json","54 system examples and 18 acceptances"),
                        ("gate-exit-008/f3-applicability.json","CAP-01/02 for F3 and the applicable threshold"),
                        ("admission/paired-service-008/run-001/f3/independent-wholeqa.json","008 Pilot Amendments Original"),
                        ("admission/paired-service-011/run-001/f3/independent-wholeqa.json","011 Pilot independent readback"),
                        ("admission/paired-service-012/run-001/f3/independent-wholeqa.json","012 Pilot independent readback"),("qualification-matrix-002/nodes.json","14 PoC and 8 Class interfaces"),
                        ("admission/q06-readback.json","Q06 Actual Test"),("admission/Q06-CR004-BLIND-001/threshold-and-role-intake.json","Q06 Original technical parameters and list of duties"),
                        ("admission/Q06-CR004-BLIND-001/commitment.json","Question 48. Keep it sealed and preserved.")):
        if (RUN/name).is_file():
            resources.append((RUN/name,label))
    model = {"baseline":ledger["baseline"],"revision":active["revision"],"ledger":pointer["ledger"]["sha256"],
             "rows":rows,"supplement":supplement}
    packed = json.dumps(model,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    html = (ROOT/"ops/confirmation_ui/reference.html").read_text(encoding="utf8")
    return html.replace("<!--RESOURCES-->"," · ".join(link(*r) for r in resources)).replace("<!--MODEL-->",packed)
