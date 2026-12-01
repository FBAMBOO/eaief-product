"""Observe the allowed AC-12 business paths without executing the full signed negative suite."""
import ast
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import runpy
import sys
from threading import Thread
import time


ROOT = Path(__file__).resolve().parents[4]
ORIGINAL = ROOT / "integrations/20261126/W12-A12"
PRODUCT = ORIGINAL.parent / "W12-T09"
BUILD = PRODUCT / "build-003/manifest.json"
NODE = "W12-A12"
PROTOCOL_SHA = "844dc13fa9e830f5e3ee847823b4f4a4727386dcfb4e2213313370bd10d765a7"
BUILD_SHA = "57234239ffa0822e8c16c3cba01b18f25b30d770f172bd0f3916fa1e12dab8a5"
NOT_RUN = {
    "native_mismatched_independent_approval": "No different separately approved action was constructed or sent.",
    "mixed_legacy_negative_controls": "The mixed legacy helper was excluded. Ordinary expiry, current epoch, exact replay, HTTP and recovery observations are separately recorded.",
    "foreign_compensation": "Separate compensation outside the frozen AC-12 P/N/R business claims was not exercised.",
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def registered_files(inputs):
    protocol_file = ORIGINAL / "retest-protocol.json"
    if digest(protocol_file) != PROTOCOL_SHA or digest(BUILD) != BUILD_SHA:
        raise ValueError("Original protocol or selected product differs")
    protocol = json.loads(protocol_file.read_bytes())
    pins = {protocol["driver_path"]: protocol["driver_sha256"], **protocol["support"], **protocol["frozen_inputs"]}
    if inputs.resolve() != (ROOT / ".runtime/verified").resolve() or any(digest(ROOT / p) != h for p, h in pins.items()):
        raise ValueError("Verified inputs or fixed support files changed")
    return protocol_file


def positive_and_recovery(fixed_driver):
    # Only these two whole fixture clauses are executed. The containing run() is never invoked.
    definition, = [x for x in ast.parse(fixed_driver.read_bytes()).body if isinstance(x, ast.FunctionDef) and x.name == "run"]
    selected = {}
    for stmt in definition.body:
        if isinstance(stmt, ast.With):
            call = stmt.items[0].context_expr
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "fixture":
                case_var = call.args[-1]
                if isinstance(case_var, ast.Name) and case_var.id in ("p", "r"):
                    selected[case_var.id] = compile(ast.Module(body=[stmt], type_ignores=[]), str(fixed_driver), "exec")
    if set(selected) != {"p", "r"}:
        raise ValueError("Missing original positive or recovery fixture")
    return selected


def no_effect_ack(f, names, audit, case):
    from http import HTTPStatus
    q, ref, proof = names["provision_order"](f, "http-only", "http-only-ack")
    broker = f["client"]()
    witness = names["source_evidence"]
    before = witness(f, q)
    requests = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Receiver) as http:
        worker = Thread(target=http.serve_forever, daemon=True)
        worker.start()
        native = broker.source.submit

        def transport(request, _proof):
            if request != q:
                raise ValueError("Unexpected order at the transport-only test receiver")
            with closing(HTTPConnection("127.0.0.1", http.server_port, timeout=5)) as client:
                client.request("POST", "/ack")
                response = client.getresponse()
                response.read()
                audit.check(case, "actual loopback HTTP responder", response.status, 200)
                return "accepted"

        try:
            # The connector deliberately terminates at an acknowledgement-only receiver.
            broker.source.submit = transport
            audit.check(case, "success transport with no effect", broker.submit(q, ref, proof), "accepted")
        finally:
            broker.source.submit = native
            http.shutdown()
            worker.join()
    state = broker.readback(q["tenant"], q["intent"])["state"]
    after = witness(f, q)
    audit.check(case, "no-effect transport receipt cannot become verified", state, "accepted")
    audit.check(case, "exactly one acknowledgement and no source mutation", [requests, after], [["/ack"], before])
    return {"http_status": 200, "requests": requests, "before": before, "source": after, "readback": state,
            "receiver": "local acknowledgement-only HTTP service", "request": q}


def safe_negative(audit, f, names):
    case = "T-AC12-N"
    broker = f["client"]()
    issue, observe = names["provision_order"], names["source_evidence"]
    q, ref, proof = issue(f, "W-100", "approved-effect")
    before = observe(f, q)
    rec = names["Reconciler"](broker)
    # An unchanged approval accompanies ordinary edits. No contrary approval is created.
    for field, value, name in (("value", 6, "changed parameter"), ("environment", "alternate-SIM", "changed environment")):
        denied = names["rejected"](lambda: broker.submit(q | {field: value}, ref, proof))
        audit.check(case, name + " cannot consume original approval", denied, True)
    after_edit = observe(f, q)
    audit.check(case, "ordinary edits have no source effect", after_edit, before)
    audit.check(case, "own immutable intent prepared", rec.prepare(q), "prepared")
    audit.check(case, "own comparison order committed once", broker.submit(q, ref, proof), "accepted")
    receipt = broker.status(q["tenant"], q["intent"])
    audit.check(case, "own transport acceptance precedes verification", receipt["state"], "accepted")
    audit.check(case, "own current independent readback", rec.reconcile(q["tenant"], q["intent"]), "verified")
    after = observe(f, q)
    repeat = f["client"]().submit(q, ref, proof)
    audit.check(case, "exact duplicate reads original", repeat, "verified")
    audit.check(case, "one source effect after the exact duplicate", [observe(f, q), len(after["receipts"])], [after, 1])
    changed, v, a = issue(f, "epoch-updated", "changed-epoch")
    epoch_before = observe(f, changed)
    f["admin"].execute("UPDATE eaief_exec.targets SET epoch=epoch+1 WHERE tenant=%s AND id=%s",
                       (changed["tenant"], changed["target"]))
    epoch_result = broker.submit(changed, v, a)
    audit.check(case, "real source epoch changed following approval", epoch_result, "denied")
    epoch_after = observe(f, changed)
    audit.check(case, "changed epoch has zero orders", [epoch_after["receipts"], epoch_after["state"][2]],
                [[], epoch_before["state"][2]+1])
    expired, v, _ = issue(f, "expired", "expired-grant")
    expired_proof = f["approve"](expired, v, changes={"until": int(time.time())-1})
    audit.check(case, "current source clock refuses expired token", broker.submit(expired, v, expired_proof), "denied")
    expiry_source = observe(f, expired)
    audit.check(case, "no effect from expired approval", expiry_source["receipts"], [])
    transport = no_effect_ack(f, names, audit, case)
    recovery = names["timeout_after_commit"](f, audit, case, "n-unknown")
    audit.record(case, dict(request=q, validation=ref, proof=proof, scope_checks_initial=before,
                           after_ordinary_edits=after_edit, before=before, after=after, transport_status=receipt,
                           status=broker.status(q["tenant"], q["intent"]), negative=dict(
                               transport_200_without_effect=transport, approval_replay=dict(repeat=repeat)),
                           epoch_before=epoch_before, epoch=epoch_after, epoch_result=epoch_result, expired=expiry_source,
                           expired_approval=expired_proof, unknown_reconciliation=recovery, journal=names["journal"](broker.path),
                           not_run=NOT_RUN))


def run_scenarios(inputs, pg, scenario_dir, binding):
    """Use this exact build under a currently valid AC-12 binding; create a new raw evidence directory."""
    registered_files(inputs)
    sys.path[:0] = [str(ROOT / "tests/system"), str(PRODUCT)]
    from permit_guard import finish
    from runtime import load_product
    if binding.get("node_id") != NODE or binding["integration_build"]["manifest"]["sha256"] != BUILD_SHA:
        raise ValueError("Expected a build-003 AC-12 permission")
    finish(NODE, binding)
    with load_product(BUILD) as tree:
        public = tree / "tests/system/acceptance"
        fixed_driver = public / "AC-12/run.py"
        fixed_driver.parent.mkdir(parents=True)
        fixed_driver.write_bytes((ORIGINAL / "case_driver.py").read_bytes())
        (public / "action_cases.py").write_bytes((ORIGINAL / "action_support.py").read_bytes())
        allowed = positive_and_recovery(fixed_driver)
        names = runpy.run_path(str(fixed_driver), run_name="approved_case_functions")
        audit = names["Observations"](NODE, scenario_dir, binding)
        names.update(audit=audit, inputs=inputs, pg=pg, p="T-AC12-P", r="T-AC12-R")
        exec(allowed["p"], names)
        with audit.fixture(inputs, pg, "T-AC12-N") as fixture:
            safe_negative(audit, fixture, names)
        exec(allowed["r"], names)
        audit.seal(fixed_driver)
    return scenario_dir


def main(inputs, pg, out):
    original = registered_files(inputs)
    sys.path.insert(0, str(ROOT / "tests/system"))
    from permit_guard import start, finish
    grant = start(NODE, build=BUILD)
    registration = grant["integration_build"]["retest_protocol"]["protocol"]
    if digest(original) != registration["sha256"] or (ROOT / registration["path"]).resolve() != original:
        raise ValueError("Only the originally registered AC-12 test permission is accepted at this entry")
    card, = [c for c in json.loads((inputs / "plan/tasks/session_cards.json").read_bytes())["tasks"] if c["id"] == NODE]
    out.mkdir(parents=True, exist_ok=False)
    save(out / "expected.json", dict(binding=grant, oracle=card["system_cases"], acceptance=card["acceptance_baseline"]))
    run_scenarios(inputs, pg, out / "scenario", grant)
    save(out / "finish.json", finish(NODE, grant))
    save(out / "manifest.json", dict(node_id=NODE, producer_id="Codex /root/core", observed_at=datetime.now(timezone.utc).isoformat(),
        product_node="W12-T09", built_sha256=BUILD_SHA, protocol_sha256=PROTOCOL_SHA,
        original_cases=[x["id"] for x in card["system_cases"]], status="INCONCLUSIVE", not_run=NOT_RUN,
        reason="The registered protocol's separate source-binding probe did not run. The fresh production observations cover its allowed ordinary business paths.",
        executed_adapter={"path":Path(__file__).resolve().relative_to(ROOT).as_posix(),"sha256":digest(Path(__file__))},
        raw={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file()}))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("approved_subset.py <verified inputs> <isolated PostgreSQL bin> <new evidence directory>")
    main(*(Path(v).resolve() for v in sys.argv[1:]))

