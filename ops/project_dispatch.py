"""Rebuild the internally approved case from original evidence and run the frozen planner."""
import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
from graphlib import TopologicalSorter
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
CASE = ROOT / "evidence/admission/project-development"
DEST = CASE / "dispatch"
PLAN_PIN = "2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0"
RELEASE_PIN = "531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604"
W_SUBJECTS = {
    "W00-T01": ("evidence/baselines/baseline-lock.json", "subject_sha256"),
    "W05-T01": ("src/eaief/gates/bounded/replay.py", "candidate"),
    "W12-T01": ("tests/evaluation/sealed/replay.py", "source_sha256"),
}
# Executing sessions recorded in the task assignments and their separate worktree histories.
EXECUTORS = {
    "baselines": "W00-T01 X-A03 X-A04 X-A05",
    "platform": "W05-T01 X-A06 X-A08 X-A09",
    "core": "X-A01 X-A02 X-A07 X-A10 X-A12",
    "root": "W12-T01 X-A11 X-A13 X-A14",
}


def check(condition, error):
    if not condition:
        raise ValueError(error)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def formatted(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def local_bytes(name):
    path = (ROOT / name).resolve()
    check(path.is_relative_to(ROOT) and path.is_file(), "Missing checked-in reference: " + str(name))
    return path.read_bytes()


def read_zip(blob, member):
    with ZipFile(BytesIO(blob)) as archive:
        return archive.read(member)


def frozen():
    workspace = ROOT.parent
    plan = workspace / "EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip"
    release = workspace / "EAIEF_F2_E3_zh.zip"
    plan_bytes, release_bytes = plan.read_bytes(), release.read_bytes()
    check(sha(plan_bytes) == PLAN_PIN and sha(release_bytes) == RELEASE_PIN, "Frozen archive changed")
    program = read_zip(plan_bytes, "EAIEF_development programme/tools/dispatch.py")
    plan_root = workspace / "EAIEF _ Development Program"
    script = plan_root / "tools/dispatch.py"
    check(script.read_bytes() == program, "Extracted scheduler differs from release")
    namespace = {"__name__": "frozen_eaief", "__file__": str(script)}
    exec(compile(program, str(script), "exec"), namespace)
    nodes, order, dag_sha = namespace["load_graph"](plan_root / "dispatch/dag.json", release)
    nested = read_zip(release_bytes, "EAIEF_F2_E3_zh/baseline/EAIEF_F2_E2_zh.zip")
    nested = read_zip(nested, "EAIEF_F2_E2_zh/baseline/EAIEF_F2_E1_zh.zip")
    nested = read_zip(nested, "EAIEF_F2_zh/baseline/EAIEF_F1.1_zh_frozen.zip")
    governance = {
        "F1.1": sha(read_zip(nested, "EAIEF_F1.1_zh/f1/SIGNING_MANIFEST.sha256")),
        "CR-F2-003": sha(read_zip(release_bytes, "EAIEF_F2_E3_zh/governance/CR-F2-003.md")),
        "PRODUCT-METHODS": sha(read_zip(release_bytes, "EAIEF_F2_E3_zh/governance/six-product-decisions.md")),
    }
    check(governance == namespace["GOVERNANCE"], "Governance originals differ")
    return namespace, nodes, order, dag_sha, governance


def archive_files(files):
    target = BytesIO()
    with ZipFile(target, "w") as archive:
        for name, data in sorted(files.items()):
            member = ZipInfo(name)
            member.create_system = 0
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, data)
    return target.getvalue()


def session(text):
    for agent in EXECUTORS:
        if agent != "root" and agent in text.lower():
            return "Codex /root/" + agent
    check("root" in text.lower(), "Unidentified session: " + text)
    return "Codex /root"


def source_review(event, subject, pool):
    proofs = []
    for name in event["evidence"]:
        if name.endswith(".evidence-index.json") or name.endswith("/manifest.json"):
            continue
        row = json.loads(pool[name])
        signer = next((row[k] for k in ("reviewer", "independent_reviewer", "actor") if k in row), None)
        if signer:
            proofs.append((name, row, session(signer)))
    check(bool(proofs) and len({r[2] for r in proofs}) == 1, "Ambiguous review: " + event["node"])
    # Some scopes bind the original review to its exact subject in a separate reviewed file.
    if subject:
        check(any(subject in row.values() for _, row, _ in proofs), "No subject pin in review: " + event["node"])
    return proofs


def original_work(event, research, inputs, issued, write_bytes):
    key = event["node"]
    if key == "X-A03":
        indexed = json.loads((CASE / "candidate-review-evidence.json").read_bytes())["items"]
        reviewed = next(item for item in indexed if item["node_id"] == "S-A03")["current_local_subject_review"]
        event = dict(event, evidence={**event["evidence"], reviewed["path"]: reviewed["sha256"]})
    index_path = next(k for k in event["evidence"] if k.endswith(".evidence-index.json"))
    index_bytes = local_bytes(index_path)
    check(sha(index_bytes) == event["evidence"][index_path], "Changed case evidence index")
    index = json.loads(index_bytes)
    check(index["node"] == key and index["schema"] == "eaief-local-evidence-v1", "Wrong case index")
    members = dict(index["files"])
    for name, expected in event["evidence"].items():
        check(members.get(name, expected) == expected, "Conflicting digest for " + name)
        members[name] = expected
    pool = {}
    for name, expected in members.items():
        data = local_bytes(name)
        check(sha(data) == expected, "Changed original: " + name)
        pool[name] = data
    if key in W_SUBJECTS:
        subject_path, review_field = W_SUBJECTS[key]
        subject = local_bytes(subject_path)
        proofs = source_review(event, None, pool)
        check(any(row.get(review_field) == sha(subject) for _, row, _ in proofs), "W card subject differs")
    else:
        pin = research[key]["subject"]
        subject_path = pin["path"]
        subject = pool[subject_path]
        check(sha(subject) == pin["sha256"], "X candidate differs")
        proofs = source_review(event, sha(subject), pool)
    pool[subject_path] = subject
    # Include runnable source and evidence referenced by the immutable subject where present locally.
    if subject_path.endswith(".json"):
        def collect(obj):
            if isinstance(obj, dict):
                paths = [(n, h) for n, h in obj.items() if isinstance(h, str) and len(h) == 64]
                if isinstance(obj.get("path"), str) and isinstance(obj.get("sha256"), str):
                    paths.append((obj["path"], obj["sha256"]))
                for name, expected in paths:
                    if name.startswith(("labs/", "experiments/", "evidence/", "src/", "tests/", "contracts/")):
                        data = local_bytes(name)
                        check(sha(data) == expected, "Candidate artifact changed: " + name)
                        pool[name] = data
                for value in obj.values():
                    collect(value)
            elif isinstance(obj, list):
                for value in obj:
                    collect(value)
        collect(json.loads(subject))
    if key == "W05-T01":
        worker = "src/eaief/gates/bounded/_sealed.py"
        pool[worker] = local_bytes(worker)
        check(sha(pool[worker]) == proofs[0][1]["worker"], "Changed reviewed G1 worker")
    author = next(session(t) for t, keys in EXECUTORS.items() if key in keys.split())
    reviewer = proofs[0][2]
    check(author != reviewer, "Technical author/reviewer collision: " + key)
    raw = write_bytes(key + "/raw.zip", archive_files(pool))
    review = dict(inputs, producer_id=author, reviewer_id=reviewer, verdict="ACCEPTED",
                  raw_sha256=raw["sha256"], original_evidence_event_time=event["at"],
                  original_technical_reviews=[{"path": n, "sha256": sha(pool[n])} for n, _, _ in proofs],
                  recorded_by="Codex /root/core", scope="Reformatting an existing bounded technical verdict")
    evidence = {"subject": write_bytes(key + "/subject", subject), "raw": raw,
                "review": write_bytes(key + "/review.json", formatted(review))}
    return dict(inputs, issued_at=issued, expires_at=None, producer_id=author, reviewer_id=reviewer,
                status="ACCEPTED", evidence=evidence)


def review_handoff(nodes, decisions, records, authority, api):
    """Immutable assignments. A separate session must actually inspect each assigned object."""
    items = {}
    for sid, decision in decisions.items():
        suffix = sid[2:]
        x = records["X-" + suffix]
        rid = "R-" + suffix
        for key in (rid, sid):
            if key == sid:
                producer, reviewer = session("core"), session("root")
            else:
                producer = x["reviewer_id"]
                if suffix in {"A10", "A12"}:
                    reviewer = session("platform")
                elif suffix in {"A03", "A04", "A05", "A11", "A13", "A14"}:
                    reviewer = session("core")
                else:
                    reviewer = session("root")
                check(reviewer not in {producer, x["producer_id"]}, "Reviewers must be separate: " + key)
            item = dict(node_id=key, binding=x["binding"], scope_id=nodes[key]["scope_id"],
                        subject=x["evidence"]["subject"], original_raw=x["evidence"]["raw"],
                        original_technical_review=x["evidence"]["review"],
                        source_X_receipt=api["fingerprint"](x), direct_dependencies=nodes[key]["deps"],
                        producer_id=producer, reviewer_id=reviewer, operation=decision["operation"])
            if key == sid:
                # Internal-only coordinates name the exact, already reviewed source and test fixture bundle.
                item["authority"] = dict(record_id=authority["source"], authority_id=authority["attributed_to"],
                                         quoted_decision=authority["answer"], status="APPROVE",
                                         source_sha256=sha((CASE / "owner-authority.json").read_bytes()),
                                         decisions_sha256=sha((CASE / "owner-decisions.json").read_bytes()))
                item["object_manifest"] = [dict(
                    environment="EAIEF internal development / isolated Windows x64 fixture for " + suffix,
                    tenant="Project fixture only in " + x["subject_sha256"],
                    site=x["binding"]["case_id"] + " / isolated local development workspace",
                    source="Sealed inputs of " + x["subject_sha256"],
                    account="Local development process; only fixture identities in the reviewed candidate",
                    adapter="Reviewed implementation of " + nodes[key]["scope_id"] + "@" + x["subject_sha256"],
                    operation=decision["operation"], adoption_operation=decision["operation"],
                    version="sha256:" + x["subject_sha256"])]
            items[key] = item
    return dict(schema="eaief-project-bound-review-handoff-v1", items=items)


def verified_card_review(key, item, pool):
    subject = pool[item["subject"]]
    opinion = json.loads(pool[item["review"]])
    producer = opinion.get("producer_id", opinion.get("executor"))
    reviewer = opinion.get("reviewer_id", opinion.get("reviewer"))
    stopped = item.get("outcome") in {"REWORK", "INCONCLUSIVE"} and item["outcome"] == opinion.get("status")
    if stopped:
        assessment = json.loads(subject)
        check(assessment.get("node_id") == key
              and assessment.get("producer_id") == producer and isinstance(opinion.get("reason"), str)
              and opinion["reason"].strip(), "Missing reason or candidate for stopped work: " + key)
    direct_review = (
        opinion.get("node_id", opinion.get("node")) == key
        and opinion.get("subject_path", opinion.get("subject", item["subject"])) == item["subject"]
        and opinion.get("subject_sha256") == sha(subject)
        and all(isinstance(actor, str) and actor.strip() for actor in (producer, reviewer))
        and producer.strip().casefold() != reviewer.strip().casefold()
        and (stopped or opinion.get("status", opinion.get("result")) in {"ACCEPTED", "ACCEPT_INTERNAL_CARD"}
             or key.startswith("X-") and opinion.get("status") == "ACCEPT_BOUNDED_F0")
    )
    if not direct_review and key.startswith("X-") and opinion.get("verdict") == "ACCEPT_BOUNDED_F0":
        source_manifest = json.loads(subject)
        replay_path = str(Path(item["review"]).parent / "replay/manifest.json").replace("\\", "/")
        producer = source_manifest.get("producer")
        direct_review = (pool.get(replay_path) == subject and source_manifest.get("node") == key
                         and producer and reviewer and reviewer != producer and bool(opinion.get("subject"))
                         and opinion["subject"] == source_manifest.get("sources"))
    check(direct_review, "Missing bounded independent acceptance: " + key)
    return opinion, producer, reviewer


def apply_additions(case_records, api, nodes, order, write_bytes, *, emit):
    sources = sorted((DEST / "additions").glob("*.json"))
    if not sources:
        return
    requests, generations, received, withdrawn = {}, {}, {}, {}
    for source in sorted((DEST / "corrections").glob("*.json")):
        raw = source.read_bytes()
        finding = json.loads(raw)
        check(finding["schema"] == "eaief-project-technical-withdrawal-v1" and finding["binding"] == case_records["binding"]
              and finding["reviewer_id"] and finding["reason"] and api["timestamp"](finding["observed_at"]) <= datetime.now(timezone.utc)
              and sha(local_bytes(finding["evidence"]["path"])) == finding["evidence"]["sha256"], "Invalid correction")
        generations["corrections/" + source.name] = sha(raw)
        for key, pin in finding["affected"].items():
            withdrawn[key, pin] = finding
    for source in sources:
        raw = source.read_bytes()
        batch = json.loads(raw)
        check(batch["binding"] == case_records["binding"], "Wrong additional case binding")
        generations[source.name] = sha(raw)
        for item in batch["technical"]:
            key = item["node"]
            check(key in nodes and key not in case_records["records"]
                  and nodes[key]["kind"] not in {"signature", "baseline"}, "Invalid additional card: " + key)
            if key in requests:
                old = requests[key]
                prior = old["artifacts"][old["subject"]]
                check(item.get("supersedes") == prior and ((key, prior) in withdrawn or old.get("outcome") in {"INCONCLUSIVE", "REWORK"}),
                      "Undeclared replacement: " + key)
            requests[key] = item
            received[key] = api["timestamp"](batch["received_at"])
    owner = {}
    if any((DEST / "owner-inputs").glob("*.json")):
        import project_scope_registration
        owner, extra = project_scope_registration.load_owner_inputs(sys.modules[__name__],api)
        generations.update(extra)
    permits={}
    now=datetime.now(timezone.utc)
    registration_order = order
    if any((DEST/"permit-inputs").glob("*.json")):
        import f4_permits
        permits,extra=f4_permits.load_inputs(sys.modules[__name__],api,now=now)
        generations.update(extra)
        generations["permit-windows"]=api["fingerprint"]({k:f4_permits.window_state(v[1],now) for k,v in permits.items()})
        # Register material builds before consuming their pins. The signed planner still evaluates its original DAG.
        prerequisites = {k: list(nodes[k]["deps"]) for k in order}
        for key, entry in permits.items():
            prerequisites[key].extend(entry[1]["target"]["product_subjects"])
        registration_order = list(TopologicalSorter(prerequisites).static_order())
    from f4_integrations import available
    from f4_repairs import all_packets
    integration_decisions={}
    for packet in all_packets() if (CASE/"f4-remediation/decisions").is_dir() else []:
        for item in packet["items"]:
            row=item.get("registered_decision")
            if row:
                pin=row["receipt_sha256"]
                generations["f4-remediation/decisions/"+pin+".json"]=pin
                prior=integration_decisions.get(item["node_id"])
                if prior is None or api["timestamp"](row["received_at"])>api["timestamp"](prior["received_at"]):
                    integration_decisions[item["node_id"]]=row
    reviewed_builds = available(ROOT,now,receipt_history=True)
    for row in reviewed_builds.values():
        pin=row["receipt_sha256"]
        generations["f4-remediation/builds/"+pin+".json"]=pin
    for row in reviewed_builds.values():
        if "retest_protocol" in row:
            pin=row["retest_protocol"]["receipt_sha256"]
            generations["f4-remediation/protocols/"+pin+".json"]=pin
    generation = api["fingerprint"](generations)
    records = dict(case_records["records"])
    for key in registration_order:
        if key in permits:
            states=api["evaluate"](nodes,order,records,case_records["binding"],DEST,now)
            product_pins = {k: row["subject_sha256"] for k, row in records.items() if states[k]["status"] == "ACCEPTED"}
            f4_permits.register(sys.modules[__name__],api,permits[key],key,nodes,states,records,case_records["binding"],write_bytes,now,product_pins)
            continue
        if key in owner:
            states = api["evaluate"](nodes, order, records, case_records["binding"], DEST, datetime.now(timezone.utc))
            project_scope_registration.register(sys.modules[__name__],api,key,owner[key],nodes,states,records,
                                                case_records["binding"],write_bytes)
            continue
        if key not in requests:
            continue
        item = requests[key]
        direct = nodes[key]["deps"]
        current = api["evaluate"](nodes, order, records, case_records["binding"], DEST, datetime.now(timezone.utc))
        if current[key]["status"] == "BLOCKED":
            continue
        check(current[key]["status"] == "READY", "Card was not ready: " + key)
        parents = {k: current[k]["receipt_digest"] for k in direct}
        check(set(item["upstream_subjects"]) == set(direct), "Upstream set mismatch: " + key)
        if any(item["upstream_subjects"][k] != (records[k]["subject_sha256"] if k in records else api["G1"]) for k in direct):
            continue
        claims = item["scope_claims"]
        if any(n in permits and not set(tokens)<=set(current[n]["grants"]) for n,tokens in claims.items()):
            continue
        pool = {}
        prefix = "additional-work/" + api["fingerprint"](item) + "/"
        sealed = DEST / prefix / "raw.zip"
        if sealed.is_file():
            with ZipFile(sealed) as archived:
                check(sorted(archived.namelist()) == sorted(item["artifacts"]), "Changed sealed member list")
                pool = {name: archived.read(name) for name in archived.namelist()}
        else:
            pool = {name: local_bytes(name) for name in item["artifacts"]}
        for name, pin in item["artifacts"].items():
            check(sha(pool[name]) == pin, "Changed card artifact: " + name)
        subject = pool[item["subject"]]
        opinion, producer, reviewer = verified_card_review(key, item, pool)
        outcome = item.get("outcome", "ACCEPTED")
        if key.startswith("SIGN-AC") and outcome=="ACCEPTED":
            from acceptance_owner import verify_signoff
            verify_signoff(key,nodes[key],dict(case_records,records=records),current,case_records["dag_sha256"],item,pool)
        check(outcome == "ACCEPTED" or (outcome == opinion.get("status") and outcome in {"INCONCLUSIVE", "REWORK"}
              and (nodes[key]["kind"] == "assessment" or key.startswith("W"))), "Invalid technical assessment outcome")
        if key.startswith("R-"):
            trial = records["X-" + key[2:]]
            check(producer != trial["producer_id"] and
                  sha(subject) == trial["subject_sha256"], "Incremental review is not independent of its trial: " + key)
        issued = api["timestamp"](opinion.get("reviewed_at", opinion.get("at")))
        parent_dates = [api["timestamp"](records[k]["issued_at"]) for k in direct if k in records]
        enrolled = max([issued, received[key], *parent_dates]).isoformat()
        raw = write_bytes(prefix + "raw.zip", archive_files(pool))
        base = dict(node_id=key, binding=case_records["binding"], scope_id=nodes[key]["scope_id"],
                    subject_sha256=sha(subject), upstream_receipts=parents, scope_claims=claims)
        review = dict(base, producer_id=producer, reviewer_id=reviewer, verdict=outcome,
                      raw_sha256=raw["sha256"], original_review=item["review"],
                      original_review_sha256=sha(pool[item["review"]]), original_reviewed_at=issued.isoformat())
        evidence = dict(raw=raw, subject=write_bytes(prefix + "subject", subject),
                        review=write_bytes(prefix + "review.json", formatted(review)))
        records[key] = dict(base, producer_id=producer, reviewer_id=reviewer, status=outcome,
                            issued_at=enrolled, expires_at=None, evidence=evidence)
        if outcome in {"INCONCLUSIVE", "REWORK"}:
            records[key]["reason"] = opinion["reason"]
        finding = withdrawn.get((key, sha(subject)))
        if finding:
            records[key] = dict(node_id=key, binding=case_records["binding"], scope_id=nodes[key]["scope_id"],
                                issued_at=finding["observed_at"], status="REWORK", reason=finding["reason"],
                                replaced_subject_sha256=sha(subject), finding=finding["evidence"])
    current = api["evaluate"](nodes, order, records, case_records["binding"], DEST, datetime.now(timezone.utc))
    check(all(current[k]["status"] in {"ACCEPTED", "REWORK", "INCONCLUSIVE", "BLOCKED"} for k in records),
          "Additional evidence did not pass frozen planner")
    envelope = dict(case_records, records=records, added_batches=generations)
    label = "progress-" + generation
    ref = write_bytes(label + ".json", formatted(envelope))
    ready = [k for k in order if current[k]["status"] == "READY" or
             current[k]["status"] == "REWORK" and not current[k]["missing"]]
    report = dict(registry=ref, recorded=list(records), accepted_count=sum(r["status"]=="ACCEPTED" for r in current.values()),
                  ready=ready, ready_product_cards=[k for k in ready if k.startswith("W")],
                  project_status_counts=dict(Counter(r["status"] for r in current.values())),
                  original_governance_current_status=None, site_release_authorizations=0, stage_acceptances=0)
    if integration_decisions:
        report["remediation_integration_decisions"]=integration_decisions
    if reviewed_builds:
        report["reviewed_isolated_builds"]={k:{field:v[field] for field in ("receipt_sha256","manifest","bundle","review","retest_protocol") if field in v}
                                           for k,v in reviewed_builds.items()}
        report["strict_ready_product_cards"]=[k for k in order if k.startswith("W") and current[k]["status"]=="READY"]
    if owner:
        report["incremental_owner_responses"]={key:value[0]["decision"] for key,value in owner.items()}
    if permits:
        report["isolated_test_permits"]={k:dict(decision=v[1]["decision"],window=f4_permits.window_state(v[1],now),
                                              status=current[k]["status"],subject_sha256=v[1]["target_sha256"]) for k,v in permits.items()}
    result_ref = write_bytes(label + "-dispatch.json", formatted(report))
    terminal_dependencies, blocked = {}, []
    for key in order:
        state = current[key]
        if state["status"]=="ACCEPTED":
            terminal_dependencies[key]=set()
            continue
        missing=state["missing"]
        terminal_dependencies[key]=(set().union(*(terminal_dependencies[k] for k in missing))
                                    if missing else {key})
        detail=nodes[key].get("detail") or {}
        blocked.append(dict(node_id=key,status=state["status"],level=nodes[key]["level"],kind=nodes[key]["kind"],
                            waiting_on=missing,unresolved_frontier=sorted(terminal_dependencies[key]),
                            reason=state["reason"],frozen_reference=nodes[key].get("reference"),
                            predicates=detail.get("predicates",[]) if isinstance(detail,dict) else []))
    blockers_ref=write_bytes(label+"-blockers.json",formatted(dict(
        registry=ref,counts=report["project_status_counts"],
        awaiting_authority_by_level=dict(Counter(n["level"] for n in blocked if n["status"]=="AWAIT_AUTHORITY")),
        nodes=blocked)))
    pending = []
    for key in order:
        if not key.startswith("S-SCOPE-") or current[key]["status"] != "AWAIT_AUTHORITY":
            continue
        review_key = "R-" + key[2:]
        if review_key not in current or current[review_key]["status"] != "ACCEPTED":
            continue
        row = records[review_key]
        item = requests[review_key]
        with ZipFile(DEST / row["evidence"]["raw"]["path"]) as archived:
            subject = json.loads(archived.read(item["subject"]))
            review = json.loads(archived.read(item["review"]))
        pending.append(dict(node_id=key, scope_id=nodes[key]["scope_id"],
                            operation=nodes[key]["detail"]["operation"], target=case_records["binding"],
                            tested=review.get("tested") or subject.get("tested") or review.get("scope"),
                            limitations=review.get("excluded") or subject.get("remaining") or
                            "Only the exact locally observed synthetic operations, inputs and versions are covered.",
                            subject_path=item["subject"], subject_sha256=row["subject_sha256"],
                            x_receipt=current["X-" + key[2:]]["receipt_digest"],
                            r_receipt=current[review_key]["receipt_digest"], review_path=item["review"],
                            review_sha256=item["artifacts"][item["review"]], status="AWAIT_AUTHORITY"))
    candidates = formatted(dict(schema="eaief-incremental-scope-candidates-v1", registry=ref,
                                environment="local isolated development, no site or release claim", items=pending))
    inbox_ref = write_bytes(label + "-scope-candidates.json", candidates)
    pointer = formatted(dict(schema="eaief-project-dispatch-current-v1", binding=case_records["binding"],
                             registry=ref, dispatch=result_ref, scope_candidates=inbox_ref,
                             blockers=blockers_ref,input_batches=generations))
    pointer_path = DEST / "current.json"
    if emit and (not pointer_path.exists() or pointer_path.read_bytes() != pointer):
        with tempfile.NamedTemporaryFile(dir=DEST, delete=False) as stream:
            stream.write(pointer)
            temporary_path = stream.name
        os.replace(temporary_path, pointer_path)
    check(pointer_path.read_bytes() == pointer, "Latest case pointer differs from verified generation")
    latest_inbox = CASE / "incremental-scope-candidates.json"
    if emit and (not latest_inbox.exists() or latest_inbox.read_bytes() != candidates):
        with tempfile.NamedTemporaryFile(dir=CASE, delete=False) as stream:
            stream.write(candidates)
            tmp = stream.name
        os.replace(tmp, latest_inbox)
    check(latest_inbox.read_bytes() == candidates, "Approval inbox differs from verified generation")
    print(json.dumps({"registry": ref, "added": list(requests), "ready_product_cards": report["ready_product_cards"],
                      "ready_total": len(ready), "project_status_counts": report["project_status_counts"]}))


def queue_card(key, subject, review, additional):
    """Stage a real signed-off technical card against the current case only."""
    api, nodes, order, _, _ = frozen()
    pointer = json.loads((DEST / "current.json").read_bytes())
    refs = {}
    for field in ("dispatch", "registry"):
        ref = pointer[field]
        data = (DEST / ref["path"]).read_bytes()
        check(sha(data) == ref["sha256"], "Changed current " + field)
        refs[field] = json.loads(data)
    study = refs["registry"]
    existing = study["records"].get(key, {})
    retry_assessment = existing.get("status") == "INCONCLUSIVE" and (nodes[key]["kind"] == "assessment" or key.startswith("W"))
    if retry_assessment:
        live = api["evaluate"](nodes, order, study["records"], study["binding"], DEST, datetime.now(timezone.utc))
        check(not live[key]["missing"], "Reassessment is waiting on upstream receipts: " + key)
    check((key in refs["dispatch"]["ready"] or retry_assessment) and nodes[key]["kind"] not in {"baseline", "signature"},
          "Card is not currently executable as technical work: " + key)
    card_targets = [ROOT / nodes[k]["detail"]["target_path"] for k in [key, *nodes[key]["deps"]]
                    if nodes[k].get("detail", {}).get("target_path")]

    def path(value):
        target = (ROOT / value).resolve()
        allowed = target.is_relative_to(ROOT) and target != ROOT and (
            target.relative_to(ROOT).parts[0] in {"evidence","experiments","labs","src","tests","contracts","integrations"} or
            any(target.is_relative_to(folder) for folder in card_targets))
        check(allowed, "Out-of-case file: " + str(value))
        return target

    def relative(target):
        return target.relative_to(ROOT).as_posix()

    files = {}
    for value in [subject, review, *additional]:
        target = path(value)
        check(target.exists(), "Missing case evidence: " + str(value))
        if target.is_file():
            files[relative(target)] = sha(target.read_bytes())
            continue
        for member in sorted(target.rglob("*")):
            if member.is_file() and "__pycache__" not in member.parts and member.suffix != ".pyc":
                path(member)
                files[relative(member)] = sha(member.read_bytes())
    parent_subjects, claims = {}, {}
    for parent in nodes[key]["deps"]:
        row = study["records"].get(parent)
        if row is None:
            check(parent in api["BASES"], "Missing accepted upstream: " + parent)
            parent_subjects[parent] = api["G1"]
            continue
        parent_subjects[parent] = row["subject_sha256"]
        if nodes[parent]["kind"] == "signature":
            grant = json.loads((DEST / row["evidence"]["authority"]["path"]).read_bytes())
            check(len(grant["object_manifest"]) == 1, "Select a named grant for the multi-object upstream: " + parent)
            claims[parent] = [api["fingerprint"](grant["object_manifest"][0])]
    if key in refs["dispatch"].get("reviewed_isolated_builds",{}):
        # Replacing a failed CASE requires start and finish evidence for the new permitted executable.
        permit = "S-SCOPE-"+key
        grant=study["records"].get(permit,{})
        target_ref=grant.get("evidence",{}).get("subject")
        check(target_ref, "Missing retest grant")
        target_bytes=(DEST/target_ref["path"]).read_bytes()
        check(sha(target_bytes)==target_ref["sha256"],"Changed retest grant")
        bound=json.loads(target_bytes).get("integration_build")
        released=refs["dispatch"]["reviewed_isolated_builds"][key]
        check(bound and bound["receipt_sha256"]==released["receipt_sha256"] and
              bound.get("retest_protocol")==released.get("retest_protocol") and bound.get("retest_protocol"),
              "Retest requires a permit for the reviewed build and protocol")
        # An independent replay may contain the same filenames. Bind the producer's own run to its subject.
        run_folder=path(subject).parent
        def receipt(name):
            original=run_folder/name
            check(relative(original) in files,"Include the subject run's "+name)
            return json.loads(original.read_bytes())
        if key=="W12-T08":
            logs=receipt("permit.json")
            start_log,end_log=logs["start"],logs["finish"]
        else:
            start_log=receipt("expected.json")["binding"]
            end_log=receipt("finish.json")
        for log in (start_log,end_log):
            check(log["node_id"]==key and log["permit"]==permit and log["target_sha256"]==parent_subjects[permit] and
                  log["integration_build"]==bound and log["authority"]==grant["evidence"]["authority"] and
                  api["timestamp"](grant["issued_at"])<=api["timestamp"](log["checked_at"])<api["timestamp"](grant["expires_at"]),
                  "Trial did not observe this exact build inside its granted window")
        check(api["timestamp"](start_log["checked_at"])<=api["timestamp"](end_log["checked_at"])<=datetime.now(timezone.utc),
              "Retest observation times out of order")
    item = dict(node=key, subject=relative(path(subject)), review=relative(path(review)),
                upstream_subjects=parent_subjects, scope_claims=claims, artifacts=files)
    verdict = json.loads(path(review).read_bytes()).get("status")
    if verdict in {"INCONCLUSIVE", "REWORK"}:
        check(nodes[key]["kind"] == "assessment" or key.startswith("W"), "Expected an executed product or assessment")
        item["outcome"] = verdict
    if not existing and (DEST/"additions"/(key+".json")).is_file():
        # A newly issued version-bound permit retires the previous trial's active receipt.
        # Bind the next attempt to the last stopped historical subject kept in the additions journal.
        prior_runs=[]
        for name,pin in sorted(pointer["input_batches"].items()):
            if name != key+".json" and not (name.startswith("zz-") and name.endswith("-"+key+".json")):
                continue
            raw=(DEST/"additions"/name).read_bytes()
            check(sha(raw)==pin, "Changed prior attempt: "+key)
            prior_runs.extend(v for v in json.loads(raw)["technical"] if v["node"]==key)
        check(prior_runs and prior_runs[-1].get("outcome") in {"REWORK","INCONCLUSIVE"}, "No historical stopped trial: "+key)
        last=prior_runs[-1]
        permit="S-SCOPE-"+key
        check(permit in parent_subjects and last["upstream_subjects"][permit]!=parent_subjects[permit],
              "Stopped attempt requires a newly bound test permit")
        prior=last["artifacts"][last["subject"]]
        check(prior!=files[item["subject"]], "Retest must produce a new subject")
        item["supersedes"]=prior
    if existing:
        prior = existing.get("replaced_subject_sha256") or existing.get("subject_sha256")
        check(prior and prior != files[item["subject"]] and (retry_assessment or existing["status"] == "REWORK"),
              "Reassessment must address a recorded finding on a new subject")
        item["supersedes"] = prior
    batch = dict(schema="eaief-project-technical-additions-v1", binding=study["binding"],
                 received_at=datetime.now(timezone.utc).isoformat(), technical=[item])
    check(re.fullmatch(r"[A-Z0-9-]+", key), "Unexpected DAG key")
    original_files={name:local_bytes(name) for name in files}
    opinion, producer, reviewer = verified_card_review(key,item,original_files)
    if key.startswith("SIGN-AC") and item.get("outcome","ACCEPTED")=="ACCEPTED":
        from acceptance_owner import verify_signoff
        states=api["evaluate"](nodes,order,study["records"],study["binding"],DEST,datetime.now(timezone.utc))
        verify_signoff(key,nodes[key],study,states,study["dag_sha256"],item,original_files)
    check(api["timestamp"](opinion.get("reviewed_at", opinion.get("at"))) <= datetime.now(timezone.utc),
          "Future technical review: " + key)
    if key.startswith("R-"):
        tested = study["records"]["X-" + key[2:]]
        check(producer != tested["producer_id"] and
              files[item["subject"]] == tested["subject_sha256"],
              "Reviewer/subject mismatch on the preceding experiment")
    # Prefix additional revisions after all first-instance inputs in the stable replay order.
    name = key + ".json" if "supersedes" not in item else "zz-" + batch["received_at"].replace(":", "-") + "-" + key + ".json"
    with (DEST / "additions" / name).open("xb") as stream:
        stream.write(formatted(batch))


def bind_reviews(review_set, candidate, case, api, nodes, order, write_bytes, *, emit):
    evidence_folder = DEST
    handoff_sha = sha(formatted(review_set))
    attested = {}
    audit_files = {}
    for file in sorted(evidence_folder.glob("attest-*.json")):
        raw = file.read_bytes()
        proof = json.loads(raw)
        check(proof["handoff_sha256"] == handoff_sha and proof["findings"], "Stale review: " + file.name)
        stamp = api["timestamp"](proof["reviewed_at"])
        check(stamp <= datetime.now(timezone.utc), "Review timestamp is in the future")
        for key, fingerprint in proof["accepted"].items():
            item = review_set["items"][key]
            check(key not in attested and proof["reviewer_id"] == item["reviewer_id"] and
                  fingerprint == api["fingerprint"](item), "Wrong reviewer or bound handoff: " + key)
            attested[key] = (file.name, proof["reviewed_at"])
        audit_files[file.name] = sha(raw)
    records = dict(candidate["records"])
    if not attested:
        return
    generation = api["fingerprint"](audit_files)
    prefix = "reviewed/" + generation + "/"
    for key in order:
        if key not in attested:
            continue
        item = review_set["items"][key]
        direct = nodes[key]["deps"]
        available = api["evaluate"](nodes, order, records, candidate["binding"], evidence_folder,
                                    datetime.now(timezone.utc))
        if any(available[k]["status"] != "ACCEPTED" for k in direct):
            continue
        check(item["direct_dependencies"] == direct, "Handoff dependency differs")
        parents = {k: available[k]["receipt_digest"] for k in direct}
        claims = {k: list(available[k]["grants"]) for k in direct if available[k]["grants"]}
        base = dict(node_id=key, binding=candidate["binding"], scope_id=nodes[key]["scope_id"],
                    subject_sha256=item["subject"]["sha256"], upstream_receipts=parents, scope_claims=claims)
        attestation_path, reviewed_at = attested[key]
        current_review = dict(base, producer_id=item["producer_id"], reviewer_id=item["reviewer_id"],
                              raw_sha256=item["original_raw"]["sha256"], verdict="ACCEPTED",
                              reviewed_handoff=api["fingerprint"](item), original_technical_review=item["original_technical_review"],
                              attestation={"path": attestation_path, "sha256": audit_files[attestation_path]},
                              original_reviewed_at=reviewed_at, recorded_by="Codex /root/core")
        review = write_bytes(prefix + key + "-review.json", formatted(current_review))
        evidence = {"subject": item["subject"], "raw": item["original_raw"], "review": review,
                    "case_review": current_review["attestation"]}
        # This is the date all referenced decisions/reviews were available, not the date of an old experiment.
        dates = [api["timestamp"](reviewed_at), api["timestamp"](candidate["prepared_at"])]
        dates.extend(api["timestamp"](records[k]["issued_at"]) for k in direct if k in records)
        record = dict(base, issued_at=max(dates).isoformat(), expires_at=None, producer_id=item["producer_id"],
                      reviewer_id=item["reviewer_id"], status="ACCEPTED", evidence=evidence)
        if key.startswith("S-"):
            check(item["authority"]["source_sha256"] == sha((CASE / "owner-authority.json").read_bytes()) and
                  item["authority"]["decisions_sha256"] == sha((CASE / "owner-decisions.json").read_bytes()),
                  "Changed owner authorization")
            authority = dict(base, authority_id=case["attributed_to"], authority_record_id=case["source"] + "/" + key,
                             role="EAIEF project owner, internal product development", operations=item["operation"],
                             decision="APPROVED", review_sha256=review["sha256"], expires_at=None,
                             object_manifest=item["object_manifest"], original_owner_statement=item["authority"],
                             approved_at=case["recorded_at"], conditions="Internal development, original scope and dependencies only")
            record["authority_id"] = authority["authority_id"]
            evidence["authority"] = write_bytes(prefix + key + "-authority.json", formatted(authority))
        records[key] = record
    result = api["evaluate"](nodes, order, records, candidate["binding"], evidence_folder, datetime.now(timezone.utc))
    check(all(result[k]["status"] == "ACCEPTED" for k in records), "Invalid final candidate: " +
          str({k: result[k]["reason"] for k in records if result[k]["status"] != "ACCEPTED"}))
    label = "registered-case" if len(attested) == len(review_set["items"]) else "partial-case-" + generation
    envelope = dict(candidate, schema="eaief-project-development-case-records-v1", records=records,
                    review_handoff_sha256=handoff_sha, independent_attestations=audit_files,
                    application="Internal product development only, not a trusted organizational snapshot",
                    original_governance_authenticated_at_cutoff_only=True)
    ref = write_bytes(label + ".json", formatted(envelope))
    ready = [k for k in order if result[k]["status"] == "READY"]
    projected = dict(schema="eaief-project-development-dispatch-v1", registry=ref, basis=envelope["application"],
                     internal_counts=dict(Counter(v["status"] for v in result.values())),
                     recorded=list(records), ready=ready, ready_product_cards=[k for k in ready if k.startswith("W")],
                     pending_peer_review=sorted(set(review_set["items"]) - set(attested)),
                     approved_pending_dependencies=sorted(k for k in attested if k not in records),
                     counts_by_kind=dict(Counter(nodes[k]["kind"] for k in ready)),
                     organization_ledger=None, site_release_authorizations=0, stage_acceptances=0)
    write_bytes(label + "-dispatch.json", formatted(projected))
    print(json.dumps({"registry": ref, "technical_and_approval_records": len(records),
                      "accepted_including_historical": projected["internal_counts"]["ACCEPTED"],
                      "ready_by_kind": projected["counts_by_kind"], "ready_product_cards": projected["ready_product_cards"],
                      "still_requiring_peer_review": projected["pending_peer_review"]}))
    if not projected["pending_peer_review"]:
        apply_additions(envelope, api, nodes, order, write_bytes, emit=emit)


def run(emit, include_reviews):
    frozen_api, nodes, order, dag_sha, governance = frozen()
    dest = DEST
    candidate_path = dest / "candidate.json"
    if emit:
        dest.mkdir(parents=True, exist_ok=True)

    def write_bytes(name, data):
        path = dest / name
        if path.exists():
            check(path.read_bytes() == data, "Changed or stale packaged output: " + name)
        elif emit:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        else:
            raise FileNotFoundError(path)
        return {"path": name, "sha256": sha(data)}

    issued = (json.loads(candidate_path.read_bytes())["prepared_at"] if candidate_path.is_file()
              else datetime.now(timezone.utc).isoformat())
    case = json.loads((CASE / "owner-authority.json").read_bytes())
    decisions = json.loads((CASE / "owner-decisions.json").read_bytes())
    packet = local_bytes("evidence/admission/requests.json")
    check(case["source"] and case["answer"] and decisions["packet_sha256"] == case["packet_sha256"] == sha(packet)
          and decisions["dag_sha256"] == case["dag_sha256"] == dag_sha, "Decision envelope mismatch")
    research = {v["node"]: v for v in json.loads(packet)["research"]}
    decisions_by_node = {v["node_id"]: v for v in decisions["decisions"]}
    check(len(decisions["decisions"]) == len(decisions_by_node) == len(research) == 14, "Decision count differs")
    for key, proposal in research.items():
        sid = "S-" + key[2:]
        dec = decisions_by_node[sid]
        check(dec["decision"] == "APPROVE" and dec["operation"] == nodes[sid]["detail"]["operation"]
              and dec["scope_id"] == nodes[sid]["scope_id"] and dec["subject_sha256"] == proposal["subject"]["sha256"],
              "Approval differs from reviewed subject/operation: " + sid)
    binding = dict(case_id=case["internal_reference"], target_id="EAIEF/internal-isolated-development",
                   target_version="sha256:" + sha(packet))
    journal = [json.loads(s) for s in local_bytes("evidence/dispatch/events.jsonl").splitlines()]
    events = {e["node"]: e for e in journal if e["state"] == "TECHNICAL_ACCEPT" and e["node"] in research.keys() | W_SUBJECTS.keys()}
    check(len(events) == 17, "Incomplete technical evidence set")
    records = {}
    for key in order:
        if key not in events:
            continue
        parents = {k: frozen_api["fingerprint"]({"scope_id": nodes[k]["scope_id"], "subject_sha256": frozen_api["G1"]})
                   for k in nodes[key]["deps"]}
        check(set(parents) <= frozen_api["BASES"].keys(), "Unexpected first-round dependencies")
        if key in W_SUBJECTS:
            subject_sha = sha(local_bytes(W_SUBJECTS[key][0]))
        else:
            subject_sha = research[key]["subject"]["sha256"]
        inputs = dict(node_id=key, binding=binding, scope_id=nodes[key].get("scope_id"),
                      upstream_receipts=parents, scope_claims={}, subject_sha256=subject_sha)
        records[key] = original_work(events[key], research, inputs, issued, write_bytes)
    candidate = dict(schema="eaief-internal-development-receipt-candidate-v1", prepared_at=issued, binding=binding,
                     dag_sha256=dag_sha, governance_verified_original_bytes=governance, records=records,
                     approval_source={"authority": sha((CASE / "owner-authority.json").read_bytes()),
                                      "decisions": sha((CASE / "owner-decisions.json").read_bytes())})
    candidate_ref = write_bytes("candidate.json", formatted(candidate))
    review_set = review_handoff(nodes, decisions_by_node, records, case, frozen_api)
    write_bytes("review-handoff.json", formatted(review_set))
    now = datetime.now(timezone.utc)
    result = frozen_api["evaluate"](nodes, order, records, binding, dest, now)
    check(all(result[k]["status"] == "ACCEPTED" for k in records), "Frozen planner rejected " +
          str({k: result[k]["reason"] for k in records if result[k]["status"] != "ACCEPTED"}))
    try:
        frozen_api["load_ledger"](candidate_path, candidate_ref["sha256"], dag_sha, nodes, list(binding.values()))
    except ValueError as exc:
        refusal = str(exc)
    else:
        raise ValueError("Internal staging artifact unexpectedly qualified as a trusted organizational export")
    ready = [k for k in order if result[k]["status"] == "READY"]
    report = dict(schema="eaief-project-dispatch-check-v1", prepared_at=issued, binding=binding,
                  candidate=candidate_ref, recorded_work=list(records), observed_project_owner_approvals=list(decisions_by_node),
                  calculation="Frozen tools/dispatch.py load_graph + evaluate over authenticated local originals and bounded technical reviews",
                  approved_source="Owner's current conversation decision bound to 14 subjects and operations",
                  original_governance_bytes=governance, current_organizational_governance_status=None,
                  formal_export=False, original_load_ledger_refusal=refusal,
                  missing_for_trusted_envelope=["Current active status for all three governance objects and G1 revocation check",
                                                "Trusted export validity window and independent authenticated pin"],
                  review_handoffs={sid: {"decision": "APPROVE", "subject_sha256": dec["subject_sha256"],
                                        "requires_bound_review_of": nodes[sid]["deps"],
                                        "scope": dec["operation"]} for sid, dec in decisions_by_node.items()},
                  frozen_status_counts=dict(Counter(v["status"] for v in result.values())), internal_ready=ready,
                  actual_field_qualifications=0, formal_stage_acceptances=0)
    write_bytes("verification.json", formatted(report))
    print(json.dumps({"candidate_sha256": candidate_ref["sha256"], "technical_records": len(records),
                      "internal_ready": len(ready), "S_owner_decisions": len(decisions_by_node),
                      "frozen_counts": report["frozen_status_counts"], "trusted_export": False}))
    if include_reviews:
        bind_reviews(review_set, candidate, case, frozen_api, nodes, order, write_bytes, emit=emit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical", action="store_true", help="Verify the predecessor project archive")
    parser.add_argument("--receipt", type=Path, help="Enroll a reviewed CR-F2-004 receipt batch")
    parser.add_argument("--prepare", action="store_true", help="create missing immutable case artifacts; default verifies")
    parser.add_argument("--bind-reviews", action="store_true", help="verify independent attestations and replay eligible decisions")
    parser.add_argument("--queue", nargs="*", metavar="ARG",
                        help="list current work; predecessor form takes NODE SUBJECT REVIEW")
    parser.add_argument("--raw", action="append", default=[], help="original evidence file or directory to include, repeatable")
    parser.add_argument("--queue-owner", nargs=3, metavar=("RESPONSE","PROVENANCE","REVIEW"),
                        help="record an attributed project owner return after independent review")
    parser.add_argument("--queue-permit",nargs=3,metavar=("RESPONSE","PROVENANCE","REVIEW"),
                        help="record attributed and independently reviewed isolated F4 test decisions")
    arguments = parser.parse_args()
    from reference_dispatch import active, run as reference_run
    if active() and not arguments.historical:
        if arguments.queue or arguments.queue_owner or arguments.queue_permit or arguments.raw:
            parser.error("Use --receipt with the current revision, exact upstream receipts and independent review")
        reference_run(refresh=arguments.prepare, record=arguments.receipt, queue=arguments.queue is not None)
        raise SystemExit(0)
    if arguments.queue is not None and len(arguments.queue) != 3:
        parser.error("The predecessor queue requires NODE SUBJECT REVIEW")
    if arguments.receipt or (arguments.historical and (arguments.prepare or arguments.queue or arguments.queue_owner or arguments.queue_permit)):
        parser.error("Select the current reference revision for new records")
    submitted = bool(arguments.queue or arguments.queue_owner or arguments.queue_permit)
    import project_scope_registration
    with project_scope_registration.case_writer(DEST) if arguments.prepare or submitted else nullcontext():
        if arguments.queue:
            queue_card(*arguments.queue, arguments.raw)
        if arguments.queue_owner:
            project_scope_registration.load_owner_inputs(sys.modules[__name__],frozen()[0],submit=arguments.queue_owner)
        if arguments.queue_permit:
            import f4_permits
            f4_permits.load_inputs(sys.modules[__name__],frozen()[0],submit=arguments.queue_permit)
        run(arguments.prepare or submitted, arguments.bind_reviews or submitted)
        if submitted or (arguments.prepare and arguments.bind_reviews):
            for utility, options in [("dispatch.py", ["--verify"]), ("build_confirmation.py", [])]:
                subprocess.run([sys.executable, "-I", "-B", str(ROOT / "ops" / utility), *options], cwd=ROOT, check=True)
