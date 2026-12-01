"""Recalculate the signed P01 predicates from actual isolated traffic and authorized product receipts."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
VERIFIED = ROOT / ".runtime/verified"
DISPATCH = ROOT / "evidence/admission/project-development/dispatch"
LOCAL = ROOT / "evidence/CHECK-P01"


def load(path):
    return json.loads(path.read_bytes())


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def pointers(node, document):
    if isinstance(node, list):
        return sum(pointers(child, document) for child in node)
    if not isinstance(node, dict):
        return 0
    if "$ref" in node:
        pointer = node["$ref"]
        assert pointer.startswith("#/")
        target = document
        for key in pointer[2:].split("/"):
            target = target[key.replace("~1", "/").replace("~0", "~")]
    return int("$ref" in node) + sum(pointers(child, document) for child in node.values())


def assess(out, *, local_only=False):
    artifacts = {}
    def artifact(path):
        k = ("verified/" + path.relative_to(VERIFIED).as_posix()) if path.is_relative_to(VERIFIED) else path.relative_to(ROOT).as_posix()
        artifacts[k] = digest(path)
        return path

    criteria = {r["id"]: r for r in load(artifact(VERIFIED/"E3/admission/poc-criteria.json")) if r["id"].startswith("P01.")}
    signed = load(artifact(VERIFIED/"plan/gates/poc_exit.json"))["assertions"]
    assert len(criteria) == 5 and all(next(r["criterion"] for r in signed if r["id"] == k) == v["criterion"] for k, v in criteria.items())
    e1 = load(artifact(VERIFIED/"E1/poc/P01/raw/index.json"))
    for item in e1:
        path = artifact(VERIFIED/"E1"/item["path"])
        assert item["sha256"] == digest(path) and item["bytes"] == path.stat().st_size
    for name in ("p01.py","generate_sdk.py","common.py","admission.proto","canonical.mjs"):
        artifact(VERIFIED/"E1/labs/service/code"/name)
    artifact(ROOT/"tests/api/r3_integration.py")
    refs = {}
    for name in ("contracts/eaief.v2.schema.json", "contracts/openapi.v2.json", "input_v1/contracts/eaief.schema.json", "input_v1/contracts/openapi.json"):
        doc = load(artifact(VERIFIED/"F11"/name))
        if "$schema" in doc:
            Draft202012Validator.check_schema(doc)
        refs[name] = pointers(doc, doc)
    schema = load(VERIFIED/"F11/contracts/eaief.v2.schema.json")
    examples = load(artifact(VERIFIED/"F11/contracts/examples.v2.json"))
    for name, demo in examples.items():
        Draft202012Validator({"$defs":schema["$defs"], "$ref":"#/$defs/" + name}, format_checker=FormatChecker()).validate(demo)

    protocol = LOCAL / "local-protocol-001"
    source = load(artifact(protocol/"summary.json"))
    assert source["result"] == "PASS" and source["failures"] == source["errors"] == 0
    for name, pin in source["inputs_sha256"].items():
        assert pin == digest(artifact(VERIFIED/"F11"/name))
    traffic = rows(artifact(protocol/"requests.jsonl"))
    assert len(traffic) == source["recorded_requests"]
    negative = [r for r in traffic if r["case"] == "seeded_mutation"]
    codes = Counter(r["response_code"] for r in negative)
    assert len(negative) == 1000 and all(code >= 400 for code in codes)
    role_matrix = Counter(r["response_code"] for r in traffic if r["case"] == "role_matrix")
    assert {str(k):v for k,v in role_matrix.items()} == source["role_matrix"]
    matrix = [r for r in traffic if r["case"] == "role_matrix"]
    rules = load(artifact(VERIFIED/"F11/contracts/command_permissions.json"))
    by_route = {"/v2"+r["path"].replace("{id}","local"):r for r in rules}
    cells = set()
    for row in matrix:
        rule = by_route[row["path"]]
        assert row["method"] == "POST" and row["response_code"] == (202 if row["role"] in rule["eligible_roles"] else 403)
        cells.add((rule["operation_id"],row["role"]))
    assert len(cells) == len(matrix) == len(rules)*len({r["role"] for r in matrix})
    duplicate = [r for r in traffic if r["case"] == "same_key"]
    ids = {r["response"]["operation_id"] for r in duplicate}
    assert len(duplicate) == 24 and len(ids) == 1 and all(r["response_code"] == 202 for r in duplicate)
    concurrent = Counter(r["response_code"] for r in traffic if r["case"] == "distinct_concurrent_keys")
    assert concurrent == {202:1, 412:11}
    legacy = {r["case"]:r["response_code"] for r in traffic if r["case"].startswith("legacy_") or r["case"] == "old_rc_write"}
    assert legacy == {"legacy_read":200, "legacy_write":403, "legacy_record_v2":422, "old_rc_write":422}
    compatibility = load(artifact(protocol/"compatibility.json"))
    signed_v1 = load(VERIFIED/"F11/input_v1/contracts/openapi.json")
    old_ops = {(path,m) for path,ops in signed_v1["paths"].items() for m in ops if m in {"get","post","put","patch","delete"}}
    assert {(r["v1_path"],r["method"]) for r in compatibility["v1_api"]} == old_ops
    assert {r["definition"] for r in compatibility["v1_records"]} == set(load(VERIFIED/"F11/input_v1/contracts/eaief.schema.json")["$defs"])

    product = LOCAL / "local-product-001"
    sdk = load(artifact(product/"manifest.json"))
    for name,pin in sdk["evidence"].items():
        assert pin == digest(artifact(product/name))
    for name,pin in sdk["sources"].items():
        assert pin == digest(artifact(ROOT/name))
    product_tests = rows(product/"assertions.jsonl")
    assert len(product_tests) == sdk["assertions"] and all(r["passed"] is True and r["actual"] == r["expected"] for r in product_tests)
    routes = rows(product/"compatibility.jsonl")
    openapi = load(VERIFIED/"F11/contracts/openapi.v2.json")
    ops = {v["operationId"] for path in openapi["paths"].values() for v in path.values() if isinstance(v,dict) and "operationId" in v}
    denied = {r["operation"]:r["denied"] for r in routes}
    assert set(denied) == ops and len(ops) == len(routes) and set(denied.values()) <= {401,403,404}
    receipts = rows(product/"receipts.jsonl")
    assert {r["operation"]:r["denied"] for r in receipts} == denied
    by_op = {r["operation"]:r for r in receipts}
    for row in routes:
        original = openapi["paths"][row["path"].removeprefix("/v2")][row["verb"].lower()]
        assert (original["operationId"],original["x-required-permission"],original.get("x-eligible-roles",[])) == (row["operation"],row["permission"],row["roles"])
        readback = by_op[row["operation"]]
        assert readback["status"] == row["schema_status"]
        assert sha256(json.dumps(readback["reply"],sort_keys=True).encode()).hexdigest() == row["reply_sha256"]
    transport = LOCAL / "local-consumer-001"
    r3 = load(artifact(transport/"run.json"))
    raw = artifact(transport/"observations.jsonl")
    assert digest(raw) == r3["evidence_sha256"] and all(r["passed"] is True for r in rows(raw)) and len(rows(raw)) == r3["passed"] == r3["assertions"]
    native = rows(artifact(VERIFIED/"E3/integration/evidence-readback/checks.jsonl"))
    assert all(r["passed"] is True for r in native)
    native_names = [r["case"] for r in native if "idempotent" in r["case"] or "authorized-GET" in r["case"]]
    assert len(native_names) >= 4
    node = LOCAL/"local-node-sdk-001"
    assert digest(artifact(node/"generated-sdk.mjs")) == digest(VERIFIED/"E1/labs/service/evidence/P01/generated-sdk.mjs")
    node_source = load(artifact(node/"node-sdk-results.json"))
    runtime = load(artifact(node/"runtime.json"))
    assert len(node_source) == 72 and all(r["actual"]["status"] == r["want"] for r in node_source)
    assert Counter(r["actual"]["status"] for r in node_source) == {202:36,403:36}
    assert len({r["actual"]["payload"]["operation_id"] for r in node_source if r["want"] == 202}) == 36
    wire = LOCAL/"local-wire-001"
    measurements = load(artifact(wire/"metrics.json"))
    wire_observations = {}
    for transport_name in ("fastapi","grpc"):
        requests = rows(artifact(wire/(transport_name+"-requests.jsonl")))
        metric = measurements[transport_name]
        assert len(requests) == metric["wire_calls"] == 1896 and metric["failures"] == metric["errors"] == 0
        wire_observations[transport_name] = dict(requests=len(requests), tests=metric["tests"], status_counts=Counter(r["status"] for r in requests))
    assert wire_observations["grpc"] == wire_observations["fastapi"]
    vectors = rows(artifact(wire/"jcs.jsonl"))
    assert vectors and all(v["python"] == v["node"] for v in vectors) and measurements["jcs_equal"] is True
    live = LOCAL/"local-r3-live-001"
    balanced = rows(artifact(live/"balanced.jsonl"))
    evolution = rows(artifact(live/"evolution.jsonl"))
    dual = load(artifact(live/"metrics.json"))
    live_runtime = load(artifact(live/"runtime.json"))
    assert len(balanced) == dual["balanced_requests"] == 432 and len(evolution) == dual["evolution_checks"] == 32
    assert all(r["status"] == r["expected"] for r in balanced+evolution)
    assert {(r["clientEd"],r["serverEd"]) for r in evolution} == {(1,1),(1,2),(2,1),(2,2)}
    assert dual["mTLS_reject_missing_cert"] and dual["duplicate_single_operation"]
    assert dual["db_operations"] == dual["db_outbox"] == dual["expected_operations"] == 130
    for name in ("transport.py","transport.cjs","task.proto","support.py"):
        artifact(VERIFIED/"E2/service/code"/name)
    for path in (ROOT/"labs/core/replay.py",VERIFIED/"E3/integration/sim_certs.py"):
        artifact(path)
    intake = []
    for receipt_path in sorted((ROOT/"evidence/admission/returns").glob("*/receipt.json")):
        receipt = load(artifact(receipt_path))
        response_path = artifact(receipt_path.with_name("response.json"))
        assert digest(response_path) == receipt["response_sha256"]
        answers = {r["item_id"]:r for r in load(response_path)["answers"]}
        for item in receipt["items"]:
            if item["item_id"] in {"Q02","Q07","Q11","ENTRY-I-IDENTITY"}:
                answer = answers[item["item_id"]]
                fields = answer["fields"]
                intake.append(dict(item_id=item["item_id"], disposition=item["disposition"], decision=answer["decision"],
                                   recorded_scope=fields.get("binding_scope",fields.get("environment")), recorded_answer=fields.get("answer"),
                                   window_end=fields.get("window_end"), timezone=fields.get("timezone"),
                                   subject_from_field=fields.get("subject_sha256")))
    observed = [
        dict(ref_occurrences=refs, schema_examples=sorted(examples), signed_groups=source["test_groups"], product_operations=len(ops),
             consumer_checks=r3["assertions"], historical_r3_bodies=r3["historical_bodies"],
             historical_r3_rest_actually_replayed=r3["rest_replayed"],
             historical_other_transport_bodies_schema_checked=r3["historical_bodies"]-r3["rest_replayed"]),
        dict(seeded_negative_responses=codes, role_matrix=role_matrix, product_route_refusal_responses=Counter(denied.values()),
             native_r3_rest_replays=r3["rest_replayed"]),
        dict(same_key_submissions=len(duplicate), operation_ids=list(ids), distinct_key_concurrency=concurrent, original_authority_readbacks=native_names,
             live_r3_unique_native_operations=dual["db_operations"], live_r3_native_outbox=dual["db_outbox"]),
        dict(retired_wire=legacy, original_definitions=len(compatibility["v1_records"]), prior_route_dispositions=len(compatibility["v1_api"])),
        dict(product_operation_rows=len(routes), product_route_methods=Counter(r["verb"] for r in routes),
             product_checks=len(product_tests), observed_http=sdk["observed_requests"], local_wire=sdk["version"],
             signed_node_command_client=dict(runtime=runtime["node_version"], binary_sha256=runtime["node_binary_sha256"], commands=36,wire_requests=len(node_source)),
             matching_transports=wire_observations, cross_runtime_canonical_vectors=len(vectors), recorded_test_only_material=intake,
             separate_r3_live_transports=Counter(r["protocol"] for r in balanced), separate_r3_protocol_evolution_requests=len(evolution),
             separate_r3_node_runtime=live_runtime)
    ]
    stage = "LOCAL_PREPARATION" if local_only else "INCONCLUSIVE"
    upstream = {}
    if not local_only:
        dag = load(artifact(VERIFIED/"plan/dispatch/dag.json"))
        spec = next(n for n in dag["nodes"] if n["id"] == "CHECK-P01")
        pointer = load(DISPATCH/"current.json")
        registry = load(artifact(DISPATCH/pointer["registry"]["path"]))["records"]
        for key in spec["deps"]:
            entry = load(artifact(DISPATCH/"additions"/(key+".json")))["technical"][0]
            subject,review = artifact(ROOT/entry["subject"]),artifact(ROOT/entry["review"])
            assert registry[key]["status"] == load(review)["status"] == "ACCEPTED"
            assert digest(subject) == registry[key]["subject_sha256"] == load(review)["subject_sha256"]
            upstream[key] = dict(subject=entry["subject"], sha256=digest(subject), review=entry["review"], reviewer=load(review)["reviewer_id"])
        assert load(ROOT/upstream["W01-T03"]["subject"])["sources"] == sdk["sources"]
        host = ROOT/upstream["W11-T02"]["subject"]
        t2 = load(host)
        for name in ("cells.json","checks.json","model-wire.json","receiver.sqlite"):
            assert t2["evidence"][name] == digest(artifact(host.parent/name))
        cells,checks,model_wire = (load(host.parent/name) for name in ("cells.json","checks.json","model-wire.json"))
        expected_cells = {(shape,mode) for shape in ("service","gateway","embedded","orchestration") for mode in ("agent_autonomous","eaief_controlled","hybrid")}
        assert {(c["shape"],c["control"]) for c in cells} == expected_cells and len(cells) == 12
        assert t2["assertions"] == len(checks) and all(r["passed"] is True for r in checks)
        assert len({c["source_receipt"] for c in cells}) == len(cells)
        assert all(c["reauthenticated_generation"] > c["generation"] and c["actual_model"]["classification"] == "actual" for c in cells)
        with closing(sqlite3.connect((host.parent/"receiver.sqlite").as_uri()+"?mode=ro",uri=True)) as witness:
            actual = {key:json.loads(raw)["delivery_id"] for key,raw in witness.execute("SELECT id,bytes FROM receive")}
        assert actual == {c["source_receipt"]:c["source_receipt"] for c in cells}
        observed[-1]["accepted_reference_host"] = dict(subject_sha256=upstream["W11-T02"]["sha256"], assertions=t2["assertions"], scope=t2["scope"],
                  observed_pairs=sorted(expected_cells), independently_read_delivery_ids=actual, model_wire_observations=len(model_wire))
    limits = ["Individually verify original signing of schema and examples; only the listed contracts and current issolated products are covered.",
              "This machine has recorded the full authentication of identity and rejection items; the enterprise identity, authorized consumer and data source policy is still running.",
              "The same key is issued with the original signature lasting readback with isolated evidence that the operational performance eligibility of the target environment is separate from that of the mission.",
              "v1 Read the old version of the note, and write and reuse of the old authorization is restricted; the enterprise maintains the client version to the authoritative list.",
              "To be fully compatible, a supported SDK/platform/version matrix, business identity and empowerment of consumers, restricted windows, long-cycle commitments and independent returns will be required from the target client owner."]
    payload = dict(node_id="CHECK-P01", producer_id="Codex /root/baselines", assessed_at=datetime.now(timezone.utc).isoformat(),
                   status=stage, scope="Signing version with double transfer, SDK, command query, operation and interface run by", full_scope_exit=False, gate_issued=False,
                   upstream=upstream, items=[dict(id=k, criterion=criteria[k]["criterion"], status="INCONCLUSIVE" if i==4 else "PASS_BOUNDED",
                   observations=observed[i], limits=limits[i]) for i,k in enumerate(sorted(criteria))],
                   artifacts=artifacts, recompute_sha256=digest(Path(__file__)), command="qualified service/python -I -B tests/api/p01_exit.py <new output>")
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("x",encoding="utf8") as stream:
        json.dump(payload,stream,indent=2,ensure_ascii=False)
        stream.write("\n")
    print(stage,digest(out))


if __name__ == "__main__":
    assess(Path(sys.argv[1]).resolve(),local_only=sys.argv[2:]==["--local"])
