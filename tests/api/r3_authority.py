"""Exercise the actual R3 worker and gateway, verify durable authority on separate connections."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from hashlib import sha256
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from eaief.api.r3 import LocalOperations
from eaief.api.r3_service import gateway, open_authority


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def run(image, runtime, contracts, output):
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    def check(name, actual, expected):
        rows.append(dict(case=name, actual=actual, expected=expected, passed=actual == expected))
        if actual != expected:
            raise AssertionError(name)

    command = json.loads((contracts / "examples.v2.json").read_bytes())["Cmd_create_task"]
    allow = dict(role="requester", read_operation=True, create_scopes=[command["scope"]])
    sessions = {t:dict(allow, tenant=t.split(":")[0], principal=t.split(":")[-1]) for t in ("sim:one", "sim:two", "other:one")}
    with tempfile.TemporaryDirectory() as temp:
        db = Path(temp, "operations.sqlite")
        grants = Path(temp, "grants.json")
        def save():
            grants.write_bytes(json.dumps(dict(environment="SIM", sessions=sessions)).encode())
        save()
        pids = []
        for attempt in range(2):
            with ExitStack() as stack:
                proc, exchange = stack.enter_context(open_authority(image, runtime, contracts, grants, db))
                pids.append(proc.pid)
                server = stack.enter_context(make_server("127.0.0.1", 0, gateway(exchange), handler_class=Quiet))
                t = Thread(target=server.serve_forever)
                t.start()
                stack.callback(t.join)
                stack.callback(server.shutdown)
                def client(token):
                    return LocalOperations(contracts, server.server_port, tenant=token.split(":")[0], token=token)
                c = client("sim:one")
                if attempt:
                    check("restart-retry", list(c.create_task(command, "fixed")), [202, accepted])
                    check("restart-read", list(c.get_operation(opid)), [200, accepted])
                    check("new-worker", pids[0] != pids[1], True)
                    continue
                status, accepted = c.create_task(command, "fixed")
                opid = accepted["operation_id"]
                check("accepted", [status, accepted["state"], accepted["result_ref"]], [202, "queued", None])
                with ThreadPoolExecutor(4) as pool:
                    retries = list(pool.map(lambda _: c.create_task(command, "fixed"), range(8)))
                check("concurrent-idempotency", {r[1]["operation_id"] for r in retries} == {opid}, True)
                check("get", list(c.get_operation(opid)), [200, accepted])
                for name, result, expected in [
                    ("conflict", c.create_task({**command, "original_prompt":"other"}, "fixed"), [409,"IDEMPOTENCY_CONFLICT"]),
                    ("wrong-session", client("sim:unissued").get_operation(opid), [401,"UNAUTHENTICATED"]),
                    ("other-principal", client("sim:two").get_operation(opid), [404,"HIDDEN"]),
                    ("other-tenant", client("other:one").get_operation(opid), [404,"HIDDEN"]),
                    ("invalid-shape", c.create_task({}, "bad"), [422,"INVALID_SCHEMA"]),
                    ("ungranted-scope", c.create_task({**command, "scope":{**command["scope"],"purpose":"other"}}, "bad"), [403,"SCOPE_DENIED"]),
                    ("mismatched-environment", c.create_task({**command, "environment":"other"}, "bad"), [422,"ENVIRONMENT_MISMATCH"]),
                ]:
                    check(name, [result[0], result[1]["code"]], expected)
                sessions["sim:one"]["read_operation"] = False
                sessions["sim:one"]["create_scopes"] = []
                save()
                for action, reply in [("read", c.get_operation(opid)), ("retry", c.create_task(command,"fixed"))]:
                    check("revoked-" + action, [reply[0], reply[1]["code"]], [403,"DENIED"])
                sessions["sim:one"].update(allow)
                save()
                with closing(http.client.HTTPConnection("127.0.0.1", server.server_port)) as conn:
                    for verb, path, wire, expect in [("GET", "/v2/operations/"+opid, "1.0", 422),
                                                    ("POST", "/v2/capabilities", "2.0.0-rc.2", 404)]:
                        conn.request(verb, path, b"{}", {"Authorization":"Bearer sim:one", "EAIEF-Contract":wire})
                        response = conn.getresponse()
                        check("rejected-"+path.split("/")[2]+"-"+wire, [response.status,json.load(response)["status"]], [expect,expect])
                # Lose the process after committing and before any subsequent client request.
                proc.kill()
                proc.wait()
        with closing(sqlite3.connect(db)) as authority:
            records = authority.execute("select id,tenant,principal,idem,response from operation").fetchall()
            check("persisted-record", [[i,t,p,k,json.loads(r)] for i,t,p,k,r in records], [[opid,"sim","one","fixed",accepted]])
            check("unique-local-outbox", authority.execute("select id,tenant,command from outbox").fetchall(), [(opid,"sim","create_task")])
    (output / "observations.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf-8")
    files = [ROOT / "src/eaief/api" / f for f in ("r3.py", "r3_worker.py", "r3_service.py")]
    files.extend([ROOT / "src/eaief/bootstrap/offline_port.py", Path(__file__).resolve()])
    report = dict(card="W01-T02", scope="isolated R3 product worker, create_task and get_operations",
                  completed=len(rows), passed=sum(r["passed"] for r in rows), child_pids=pids,
                  work={str(p.relative_to(ROOT).as_posix()):sha256(p.read_bytes()).hexdigest() for p in files},
                  evidence_sha256=sha256((output / "observations.jsonl").read_bytes()).hexdigest(),
                  frame_limit_bytes=1048576, durable_effects="synthetic local admission only", formal_acceptance=False)
    (output / "run.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(f"{report['passed']}/{len(rows)}; {output}")


if __name__ == "__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:]))
