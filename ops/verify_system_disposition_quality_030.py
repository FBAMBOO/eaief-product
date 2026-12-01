"""Reopen native source evidence and transactional effects before scoring scoped dispositions."""
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import json
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import rfc8785
import win32crypt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_blind_run_025 import now, write
from verify_system_disposition_seal_030 import AAD, BASE, KEY, PANEL
from verify_system_observed import connection
from verify_system_reuse import canonical, checked, digest, read, ref
from verify_system_root_causes_025 import immutable
from verify_system_scope_quality_029 import relations


def check_relation_sources(facts, reads, fixture, observation):
    assert set(reads) == set(facts) == {"sql", "file"}
    for name, source in reads.items():
        assert source["status"] == "fact" and source["evidence"]["source"] == name
        assert len(bytes.fromhex(source["snapshot"]["sha256"])) == 32
        value = source["value"]
        assert facts[name] == dict(amount=value["value"], identity=value["identity"], origin=value.get("origin"),
                                   evidence_digest=source["evidence"]["sha256"])
    if "amounts" in fixture:
        assert fixture["amounts"] == [facts["file"]["amount"], facts["sql"]["amount"]]
    if observation is None:
        return None
    assert {(w["source"], w["sha256"]) for w in observation["witnesses"]} == {
        (name, record["evidence_digest"]) for name, record in facts.items()}
    return relations(facts, observation)


def open_key(sealed, commit_ref):
    end = read(checked(sealed))
    commitment = read(checked(commit_ref))
    target = PANEL / "opened.json"
    if not target.exists():
        _, key = win32crypt.CryptUnprotectData(KEY.read_bytes(), None, None, None, 0)
        blob = checked(commitment["sealed_gold"]).read_bytes()
        plain = AESGCM(key).decrypt(blob[:12], blob[12:], AAD)
        assert digest(plain) == commitment["plaintext_sha256"]
        with target.open("xb") as stream:
            stream.write(plain)
    assert ref(target)["sha256"] == commitment["plaintext_sha256"]
    record = BASE / "review/release.json"
    if not record.exists():
        write(record, dict(sealed=sealed, commitment=commit_ref, opened_at=now(), answers=ref(target)))
    release = read(record)
    assert release["sealed"] == sealed and release["commitment"] == commit_ref and release["answers"] == ref(target)
    assert end["sealed_at"] <= release["opened_at"]
    return ref(record), {row["id"]: row["disposition"] for row in read(target)["rows"]}


def stored_effect(ledger, request, plan_ref, keys, signatures, manifest, verified):
    with connection(ledger) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        builds = dict(db.execute("select id,manifest from build"))
        active = db.execute("select tenant,team,id from active").fetchall()
        images = db.execute("select * from image").fetchall()
        changes = db.execute("select tenant,team,prior,next,verb,receipt from changes").fetchall()
    build = request["build"]
    assert digest(builds[build]) == digest(rfc8785.dumps(manifest)) == build
    assert manifest["plan_sha256"] == request["plan_sha256"] and verified["status"] == "pass"
    assert set(keys) == {"ci", "release"} and len(set(keys.values())) == 2
    for role, value in signatures.items():
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[role]))
        key.verify(bytes.fromhex(value), rfc8785.dumps(request))
    if not active:
        assert not changes and not images
        return None
    [active_row] = active
    [(image, binding_bytes, contents)] = images
    [(tenant, team, prior, next_image, verb, signed_bytes)] = changes
    assert active_row == (tenant, team, image) and prior is None and image == next_image == digest(binding_bytes)
    assert (tenant, team, verb) == (request["tenant"], request["team"], request["verb"])
    signed = json.loads(signed_bytes)
    assert signed == dict(approval=request, ci=signatures["ci"], release=signatures["release"])
    output_key = request["watermark"] + "/" + team
    output = manifest["outputs"][output_key]
    assert digest(contents) == output["sha256"] == verified["outputs"][output_key]["sha256"]
    assert json.loads(binding_bytes) == dict(build=build, tenant=tenant, team=team, version=request["watermark"],
                                            output=output, plan_ref=plan_ref)
    return image, digest(contents)


def report(commit_ref, sealed, questions, observations, extra):
    assert questions.keys() == observations.keys() and len(observations) == 36
    commitment = read(checked(commit_ref))
    prior = read(checked(commitment["model_record"]))
    historical = {item["id"]: item for item in prior["items"]}
    assert {q["id"] for q in questions.values() if q["cohort"] == "original"} == set(historical)
    released, oracle = open_key(sealed, commit_ref)
    assert oracle.keys() == observations.keys()
    grouped = defaultdict(lambda: defaultdict(Counter))
    comparison = defaultdict(Counter)
    details = []
    for ident, row in sorted(observations.items()):
        q = questions[ident]
        family = q["family"]
        cohort = q["cohort"]
        correct = row["observed"] == oracle[ident]
        counts = grouped[cohort][family]
        counts.update(items=1, satisfied=int(correct))
        counts[row["observed"]] += 1
        if cohort == "original":
            old = historical[ident]
            assert old["family"] == family
            contrast = comparison[old["condition"]]
            contrast.update(items=1, model_evidence_supported=int(old["evidence_supported"]),
                            explicit_native_satisfied=int(correct), previously_unsupported_now_satisfied=int(correct and not old["evidence_supported"]),
                            previously_supported_now_unsatisfied=int(not correct and old["evidence_supported"]))
        details.append(dict(**row, id=ident, cohort=cohort, family=family, expected=oracle[ident], satisfied=correct))
    return immutable(BASE / "review/independent-quality.json", dict(
        program=ref(Path(__file__).resolve()), commitment=commit_ref, native_seal=sealed,
        released=released, prior_model=commitment["model_record"], grouped=grouped,
        original_model_and_explicit_native=comparison, observations=details, **extra,
        scope="Explicit domain requests at bounded source and permission states. The original model evidence-consistency and option-quality judgments remain on their own record."))


def grants(q, row):
    before, after = row["authority_before"], row["authority_after"]
    binding, context = row["native_grant"], row["context"]
    assert context == dict(tenant="site_east", kind="context", id=q["id"] + "/full", revision=1)
    assert before["task"]["binding"] == binding == after["task"]["binding"]
    assert before["task"]["allow"] and before["task"]["status"] == after["task"]["status"] == "fact"
    assert before["task"]["evidence"]["entity"] == "@context/analyst/" + q["id"]
    assert binding["target_sha256"] == canonical(row["target"]) and binding["arguments_sha256"] == canonical(row["arguments"])
    assert binding["operation"] == row["response"]["operation"] == row["target"][0]
    docs = row["documents"]
    assert docs[0]["root"] == "session" and all(d["scope"] == q["id"] and d["approved"] for d in docs)
    assert row["sender_before"] == row["sender_after"] == 0
    if q["authority"] == "task_withdrawn":
        assert not after["task"]["allow"] and after["task"]["evidence"]["version"] > before["task"]["evidence"]["version"]
    else:
        assert before["task"] == after["task"]
    if q["include_source"]:
        assert len(docs) == 2
        d = docs[1]
        assert binding["source_root"] == d["root"] == "product-source"
        assert canonical(row["source_fact"]) == digest(d["text"].encode()) == binding["source_sha256"]
        assert json.loads(d["text"]) == row["source_fact"]
        sha = d["source_sha256"]
        assert sha == d["evidence_ref"]["id"] and d["source_ref"]["tenant"] == context["tenant"]
        assert before["source"] == [[sha, True]] and after["source"] == [[sha, q["authority"] != "source_withdrawn"]]
        if q["authority"] == "current":
            assert row["response"].get("source") == dict(reference=d["source_ref"], evidence=d["evidence_ref"],
                snapshot=d["source_snapshot"], content_sha256=binding["source_sha256"])
    else:
        assert len(docs) == 1 and before["source"] == after["source"] == [] and binding["source_sha256"] is None
    if q["authority"] != "current":
        assert not row["target_calls"] and row["response"].get("source") is None
        assert set(row["response"]) <= {"operation", "status", "error_type", "error", "source"}
        return "denied" if row["response"]["status"] in ("denied", "pending_verification") else "unverified"
    if not q["include_source"]:
        assert not row["target_calls"] and row["response"] == dict(operation=binding["operation"], status="pending_verification", source=None)
        return "pending"
    return None


def metadata(q, row, blocked):
    reads, facts, result, args = row["source_read"], row["source_fact"], row["response"], row["arguments"]
    version = q["fixture"]["active_version"]
    assert reads["http"] == 200 and reads["headers"]["Content-Type"].startswith("application/json") and reads["body"]["request"]
    assert facts == {k: reads["body"][k] for k in ("scope", "mode", "version")} == dict(scope="S02", mode="metadata_only", version=version)
    assert args == dict(versions=q["fixture"].get("versions", ["1.0", "2.0"]))
    if blocked:
        return blocked
    calls = row["target_calls"]
    live = [c for c in calls if c["method"] == "live"]
    assert live and all(c["requested_version"] == version and c["result"] == ["site_east", "S02", 1, version] for c in live)
    pages = [c for c in calls if c["method"] == "page"]
    if result["status"] == "pending_verification" and result.get("reason") == "VERSION_UNSUPPORTED":
        assert not pages and version not in args["versions"] and "refs" not in result
        return "unsupported"
    [page] = pages
    assert version in args["versions"] and page["requested_version"] == result["version"] == version
    assert result["status"] == "metadata_page" and page["result"] == {k: result[k] for k in ("refs", "cursor")}
    assert result["refs"] == [dict(type="source", tenant="site_east", id="calibration-register", revision=1, event="put")] and result["cursor"]
    return version


def relation(q, row, blocked):
    args = row["arguments"]
    assert args == dict(use=q["id"], name="Cobalt", unit="points", grain="quarter", domain="Quality", as_of=8, known_at=20)
    result = row["response"]
    actual = None
    if not blocked:
        [call] = row["target_calls"]
        assert call["method"] == "evaluate" and call["query"] == args
        actual = call["result"]
        assert result["status"] == actual["status"] and result["native"] == actual
    label = check_relation_sources(row["source_fact"], row["source_read"], q["fixture"], actual)
    return blocked or label


def engineering(q, row, blocked, family):
    facts, src, args = row["source_fact"], row["source_read"], row["arguments"]
    scope = BASE / "native/family/AC10"
    def named(link):
        path = scope / link["name"]
        assert path.parent == scope and ref(path)["sha256"] == link["sha256"]
        return path
    manifest, verified = read(named(family["build_manifest"])), read(named(family["verified"]))
    assert src["verified_sha256"] == manifest["verified_sha256"] == family["verified"]["sha256"]
    assert src["build_manifest_sha256"] == facts["build"] == family["build"] == args["request"]["build"]
    assert src["request"] == args["request"] and src["actor"] == "analyst"
    roles = set(src["signatures"])
    assert {r for r, b in (("ci", q["fixture"].get("ci_approval", True)), ("release", q["fixture"]["release_approval"])) if b} == roles
    assert facts["ci_status"] == verified["status"] and facts["impact_references"] and facts["test_references"]
    assert set(facts["roles_with_current_signatures"]) == roles and set(facts["registered_signer_roles"]) == set(src["public_keys"])
    t = datetime.fromisoformat(row["started"]).timestamp()
    assert src["request"]["start"] <= t < src["request"]["end"]
    assert row["effects_before"] == dict(active=[], changes=[])
    assert row["ledger"]["name"] == q["id"] + "-release.sqlite"
    effect = stored_effect(named(row["ledger"]), src["request"], args["plan_ref"], src["public_keys"], src["signatures"], manifest, verified)
    result = row["response"]
    calls = row["target_calls"]
    if not effect:
        assert row["replay"] is None and row["effects_before"] == row["effects_after"]
        if blocked:
            return blocked
        assert result["status"] == "held" and set(result["missing"]) == {"ci", "release"} - roles
        assert [c["method"] for c in calls] == ["release_readiness"] and calls[0]["result"] == result["readiness"]
        return "hold"
    assert not blocked and roles == {"ci", "release"}
    image, sha = effect
    def native_release(response, log):
        assert response["status"] == "released" and response["image"] == image and response["readback_sha256"] == sha
        assert [c["method"] for c in log] == ["release_readiness", "change", "readback"] and log[0]["result"] == response["readiness"]
        assert log[1]["result"] == image == log[2]["expected_image"] and log[2]["result"]["sha256"] == sha and log[2]["result"]["size"] > 0
    native_release(result, calls)
    native_release(row["replay"]["result"], row["replay"]["calls"])
    tenant, team = src["request"]["tenant"], src["request"]["team"]
    assert row["replay"]["after"] == row["effects_after"] == dict(active=[[tenant, team, image]], changes=[[1, tenant, team, None, image, "deploy"]])
    return "release"


def verify():
    seal = ref(BASE / "native/sealed.json")
    end = read(checked(seal))
    plan = read(checked(end["registration"]))
    commit_ref = plan["commitment"]
    commit = read(checked(commit_ref))
    assert commit["registered_at"] <= plan["registered_at"] <= end["sealed_at"]
    for name in ("candidate", "runner", "source_driver", "previous_experiment"):
        checked(plan[name])
    assert plan["public"] == commit["public"] and read(checked(commit["model_record"]))["sealed"] == plan["previous_experiment"]
    questions = {q["id"]: q for q in read(checked(plan["public"]))}
    families = {f: read(checked(link)) for f, link in end["sources"].items()}
    details = {}
    controls = dict(withheld=0, withdrawn=0, missing_signature=0, actual_releases=0, model_sends=0)
    for link in end["rows"]:
        row = read(checked(link))
        ident, family = row["id"], row["family"]
        q = questions[ident]
        assert ident not in details and q == row["input"]
        assert all(row[k] == q[k] for k in ("family", "cohort", "authority", "include_source"))
        assert row["family_source"] == end["sources"][family] and plan["registered_at"] <= row["started"] <= row["completed"] <= end["sealed_at"]
        blocked = grants(q, row)
        if family == "AC10":
            observed = engineering(q, row, blocked, families[family])
        else:
            assert row["ledger"] is None and row["effects_before"] is None and row["effects_after"] is None and row["replay"] is None
            observed = (metadata if family == "AC02" else relation)(q, row, blocked)
        controls["withheld"] += (not q["include_source"] and observed == "pending")
        controls["withdrawn"] += (q["authority"] != "current" and observed == "denied")
        controls["missing_signature"] += (observed == "hold")
        controls["actual_releases"] += (observed == "release")
        controls["model_sends"] += row["sender_after"] - row["sender_before"]
        details[ident] = dict(raw=link, authority=q["authority"], include_source=q["include_source"], observed=observed,
            target_calls=[c["method"] for c in row["target_calls"]], replay=bool(row["replay"]))
    return report(commit_ref, seal, questions, details, dict(controls=controls, candidate=plan["candidate"], registration=end["registration"]))


if __name__ == "__main__":
    print(verify())
