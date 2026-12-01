"""Replay W01-T02's bounded consumer on an isolated, mutually authenticated loopback fixture."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
from hashlib import sha256
from http import HTTPStatus
import http.client
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler
from jsonschema import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from eaief.api.r3 import LocalOperations


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def run(inputs, out):
    out.mkdir(parents=True, exist_ok=False)
    pins = {}

    def bind(path, expected=None, *, base=ROOT):
        raw = (base / path).read_bytes()
        digest = sha256(raw).hexdigest()
        if expected is not None and digest != expected:
            raise ValueError(f"Changed input: {path}")
        pins[path] = digest
        return raw

    subject = json.loads(bind("evidence/X-A10/001/subject.json", "9b14d0cac512045e3dccb16554140d83d8f8e0c3526b39fb081bd5f8a960dfc9"))
    for p, digest in subject["frozen_baseline_coordinates"].items():
        bind(p, digest, base=inputs)
    contracts = inputs / "F11/contracts"
    for p, expected in json.loads(bind("contracts/import.json"))["members"].items():
        bind(p, expected, base=inputs)
    manifest = json.loads(bind("evidence/X-A10/001/manifest.json"))
    corpus = []
    for file in ("balanced", "evolution"):
        p = "evidence/core/X-A10/transport-01/" + file + ".jsonl"
        corpus.extend(map(json.loads, bind(p, manifest["evidence"][p]).splitlines()))
    e3 = [json.loads(line) for line in bind("E3/integration/evidence-readback/checks.jsonl", base=inputs).splitlines()]
    reference = next(row for row in e3 if row["case"] == "pre-existing-signed-admission-boundary")
    assert reference["expected"] == reference["actual"] == [202, 0] and reference["passed"]
    bind("src/eaief/api/r3.py")
    bind("tests/api/r3_integration.py")
    bind("evidence/admission/project-development/owner-decisions.json")
    sys.path[:0] = [str(inputs / "F11/f1/p01"), str(inputs / "E3/integration")]
    import test_p01 as signed
    from sim_certs import issue
    rows = []

    def check(name, actual, expected):
        rows.append(dict(case=name, actual=actual, expected=expected, passed=actual == expected))
        if actual != expected:
            raise AssertionError(name)

    try:
        with ExitStack() as stack:
            tls = Path(stack.enter_context(TemporaryDirectory()))
            issue(tls)
            server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_tls.load_cert_chain(tls / "server.pem", tls / "server.key")
            server_tls.load_verify_locations(tls / "ca.pem")
            server_tls.verify_mode = ssl.CERT_REQUIRED
            client_tls = ssl.create_default_context(cafile=tls / "ca.pem")
            client_tls.load_cert_chain(tls / "client.pem", tls / "client.key")
            fixture = signed.ContractTests()
            fixture.setUp()
            stack.callback(fixture.doCleanups)
            simulated = {}

            def app(env, start):
                if simulated:
                    status, body = simulated["reply"]
                    start(f"{status} {HTTPStatus(status).phrase}", [("Content-Type", "application/json")])
                    return [json.dumps(body).encode()]
                return fixture.app.wsgi(env, start)

            server = stack.enter_context(make_server("127.0.0.1", 0, app, handler_class=Quiet))
            server.socket = server_tls.wrap_socket(server.socket, server_side=True)
            worker = Thread(target=server.serve_forever)
            worker.start()
            stack.callback(worker.join)
            stack.callback(server.shutdown)
            port = server.server_port
            def client(tenant, token):
                return LocalOperations(contracts, port, tenant=tenant, token=token, tls_context=client_tls)

            current = client("sim", "sim:requester")
            other = client("second", "second:requester")
            guest = client("sim", "sim:guest")
            command = signed.EX["Cmd_create_task"]
            status, operation = current.create_task(command, "admission-1")
            check("new-admission", [status, operation["state"], operation["result_ref"]], [reference["actual"][0], "queued", None])
            check("same-key", list(current.create_task(command, "admission-1")), [202, operation])
            opid = operation["operation_id"]
            check("operation-get", list(current.get_operation(opid)), [200, operation])
            for case, reply, expected in [
                ("conflicting-command", current.create_task({**command, "original_prompt": "different synthetic prompt"}, "admission-1"), [409,"IDEMPOTENCY_CONFLICT"]),
                ("guest-command", guest.create_task(command, "guest"), [403,"DENIED"]),
                ("cross-tenant-read", other.get_operation(opid), [404,"HIDDEN"]),
                ("unissued-read", current.get_operation("never-issued"), [404,"HIDDEN"]),
                ("malformed-command", current.create_task({}, "missing-fields"), [422,"INVALID_SCHEMA"]),
            ]:
                check(case, [reply[0], reply[1]["code"]], expected)
            fixture.app.grants.remove(("read_operation", "sim", "requester-user"))
            status, denied = current.get_operation(opid)
            check("read-after-revocation", [status, denied["code"]], [403, "DENIED"])
            for method, path in [("POST", "/v2/tasks"), ("GET", "/v2/operations/" + opid)]:
                with closing(http.client.HTTPSConnection("127.0.0.1", port, context=client_tls)) as wire:
                    wire.request(method, path, json.dumps(command), {"EAIEF-Contract":"1.0", "Authorization":"Bearer sim:requester"})
                    response = wire.getresponse()
                    body = json.load(response)
                    signed.checked("Problem", body)
                    check("legacy-" + method, [response.status, body["code"]], [422, "UNSUPPORTED_CONTRACT"])
            with closing(sqlite3.connect(fixture.path)) as db:
                stored = db.execute("select tenant, principal, name, response from operation").fetchall()
                check("authority-operation", [(t, who, n, json.loads(b)) for t, who, n, b in stored],
                      [("sim", "requester-user", "create_task", operation)])
                check("outbox", db.execute("select id, tenant, command from outbox").fetchall(), [(opid, "sim", "create_task")])
            for i, sample in enumerate(corpus):
                status, expected = sample["status"], sample.get("body", sample.get("response"))
                signed.checked("Operation" if status == 202 else "Problem", expected)
                if sample.get("protocol") == "http":
                    simulated["reply"] = status, expected
                    check("r3-rest-" + str(i), list(current.create_task(command, "replay-corpus")), [sample["expected"], expected])
                else:
                    check("signed-body-only-" + str(i), status, sample["expected"])
            simulated["reply"] = 200, {**operation, "state":"unknown_effect"}
            check("uncertain-effect", list(current.get_operation(opid)), [200, simulated["reply"][1]])
            for case, status, body in [
                ("unexpected-status", 201, operation), ("wrong-tenant", 200, {**operation, "tenant":"other"}),
                ("wrong-producer", 200, {**operation, "producer_ref":"sim:M01"}),
                ("wrong-read-id", 200, {**operation, "operation_id":"different", "status_url":"/v2/operations/different"}),
                ("wrong-read-url", 200, {**operation, "status_url":"/v2/tasks"}),
                ("incomplete-body", 200, {"operation_id":opid}), ("wrong-problem-status", 404, {**denied, "status":403}),
            ]:
                simulated["reply"] = status, body
                try:
                    current.get_operation(opid)
                except (ValueError, ValidationError):
                    check(case, "rejected", "rejected")
                else:
                    check(case, "accepted", "rejected")
    finally:
        (out / "observations.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    checks = sum(r["passed"] for r in rows)
    summary = dict(task="W01-T02", scope="restricted consumer + signed local producer fixture; no formal card acceptance",
                   evidence_time=datetime.now(timezone.utc).isoformat(), inputs=pins, assertions=len(rows), passed=checks,
                   rest_replayed=sum(r["case"].startswith("r3-rest-") for r in rows), historical_bodies=len(corpus),
                   evidence_sha256=sha256((out / "observations.jsonl").read_bytes()).hexdigest(),
                   python=sys.version, implementation_path=sys.executable, dependencies={n:version(n) for n in ("jsonschema", "rfc8785")})
    (out / "run.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{checks}/{len(rows)} assertions, {summary['rest_replayed']} REST corpus replies; {out}")


if __name__ == "__main__":
    run(*[Path(arg).resolve() for arg in sys.argv[1:]])
