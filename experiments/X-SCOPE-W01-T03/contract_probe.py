"""Generate and execute a per-operation client matrix against P01 and a read-only contract double."""
from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import sys
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def run(inputs, out):
    root = Path(__file__).resolve().parents[2]
    lock = json.loads((root / "contracts/import.json").read_bytes())
    for name, pin in lock["members"].items():
        if hashlib.sha256((inputs / name).read_bytes()).hexdigest() != pin:
            raise ValueError(name)
    f1 = inputs / "F11"
    sys.path.insert(0, str(f1 / "f1/p01"))
    import test_p01 as signed
    api = json.loads((f1 / "contracts/openapi.v2.json").read_bytes())
    routes = {op["operationId"]:(verb.upper(), "/v2"+path, op) for path, methods in api["paths"].items() for verb, op in methods.items()}
    fixture = signed.ContractTests()
    fixture.setUp()
    records, grants = {}, set()
    double = False
    rows = []
    def witness(kind):
        if kind.startswith("Page_"):
            return dict(items=[witness(kind[5:])], next_cursor=None, snapshot_ref="sim:fixture-1")
        value = signed.sample(signed.DEFS[kind])
        if kind in signed.EX:
            value = signed.EX[kind]
        elif kind == "PlanRecord":
            value["proposal"] = signed.fixture("propose_plan")["proposal"]
        elif kind == "Validation":
            value["status"] = "not_run"
        elif kind == "SufficiencyReport":
            value["decision"] = "NotEvaluated"
        elif kind == "Event":
            value["data"] = signed.sample(signed.DEFS["EventData_task_received"])
        signed.checked(kind, value)
        return value

    def app(env, start):
        key = env["PATH_INFO"]
        if not double or env["REQUEST_METHOD"] != "GET" or key not in records:
            return fixture.app.wsgi(env, start)
        token = env.get("HTTP_AUTHORIZATION", "")
        if (token, key) not in grants:
            return fixture.app.wsgi({**env, "HTTP_AUTHORIZATION":""}, start)
        media, payload = records[key]
        start("200 OK", [("Content-Type", media)])
        return [payload]

    try:
        with make_server("127.0.0.1", 0, app, handler_class=Quiet) as host:
            server = Thread(target=host.serve_forever)
            server.start()
            def send(verb, path, actor, *, body=None, key="k", etag=None):
                headers = {"Authorization":"Bearer "+actor, "EAIEF-Contract":signed.WIRE, "Idempotency-Key":key}
                if etag is not None:
                    headers["If-Match"] = etag
                with closing(http.client.HTTPConnection("127.0.0.1", host.server_port, timeout=5)) as net:
                    net.request(verb, path, None if body is None else json.dumps(body).encode(), headers)
                    reply = net.getresponse()
                    data = reply.read()
                    return reply.status, data.decode() if reply.headers.get_content_type() == "text/event-stream" else json.loads(data)
            try:
                created = send("POST", "/v2/tasks", "sim:requester", body=signed.EX["Cmd_create_task"], key="seed")[1]
                for name, (verb, template, op) in routes.items():
                    path = template.replace("{id}", created["operation_id"] if name == "get_operations" else "local")
                    if verb == "POST":
                        rule = signed.COMMANDS[name]
                        assert rule["permission"] == op["x-required-permission"] and rule["eligible_roles"] == op["x-eligible-roles"]
                        etag = None
                        if rule["requires_if_match"]:
                            with closing(sqlite3.connect(fixture.path)) as db:
                                rev = db.execute("select rev from target where tenant='sim' and kind=? and id='local'", (path.split("/")[2],)).fetchone()[0]
                                etag = f'"{rev}"'
                        body = signed.fixture(name)
                        role = rule["eligible_roles"][0]
                        status, data = send(verb, path, "sim:"+role, body=body, key=name, etag=etag)
                        denied, problem = send(verb, path, "sim:guest", body=body, key=name, etag=etag)
                        repeated = send(verb, path, "sim:"+role, body=body, key=name, etag=etag)
                        assert status == 202 and denied == 403 and repeated == (status, data), name
                        signed.checked("Operation", data)
                        signed.checked("Problem", problem)
                        provider, canonical_status = "signed-P01-command", status
                    else:
                        role = "requester"
                        canonical_status, data = send(verb, path, "sim:requester")
                        if name == "get_operations":
                            assert canonical_status == 200 and data == created
                            denied, problem = send(verb, path, "second:requester")
                            status, provider = canonical_status, "signed-P01-operation"
                        else:
                            assert canonical_status == 404, name
                            media, schema = next(iter(op["responses"]["200"]["content"].items()))
                            typ = schema["schema"].get("$ref", "").split("/")[-1]
                            data = witness(typ) if typ else "id: 1\nevent: task.received\ndata: "+json.dumps(witness("Event"))+"\n\n"
                            if typ:
                                signed.checked(typ, data)
                            records[path] = media, (json.dumps(data) if typ else data).encode()
                            grants.add(("Bearer sim:requester", path))
                            double = True
                            status, observed = send(verb, path, "sim:requester")
                            assert status == 200 and observed == data
                            grants.remove(("Bearer sim:requester", path))
                            denied, problem = send(verb, path, "sim:requester")
                            double = False
                            provider = "read-only-contract-double"
                        signed.checked("Problem", problem)
                        assert denied in (401,404)
                    rows.append(dict(operation=name, method=verb, template=template, applicable_role=role,
                                     declared_errors=sorted(s for s in op["responses"] if int(s)>=400), provider=provider,
                                     original_service_status=canonical_status, status=status, denied=denied, reply=data, denial=problem))
            finally:
                host.shutdown()
                server.join()
    finally:
        fixture.doCleanups()
    out.mkdir(parents=True, exist_ok=False)
    raw = "".join(json.dumps(r, ensure_ascii=False)+"\n" for r in rows).encode()
    (out / "operations.jsonl").write_bytes(raw)
    report = dict(scope="X-SCOPE-W01-T03 F0 contract experiment", producer="Codex /root/platform", operations=len(rows),
                  signed_producer=len([r for r in rows if r["provider"].startswith("signed")]),
                  read_only_double=len([r for r in rows if r["provider"]=="read-only-contract-double"]),
                  public_version=api["info"]["version"], v1="No v2 write rights; reauthorization for every adapted read.",
                  limitations="Unimplemented signed P01 reads were separately probed, then exercised only against a schema-bound, scoped synthetic read fixture. No formal adoption.",
                  assertions="positive and denied reply per route; duplicate command replay on all POST routes; schema and HTTP validation",
                  observation_sha256=hashlib.sha256(raw).hexdigest(), source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (out / "manifest.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")
    print(report["operations"],report["signed_producer"],report["read_only_double"])


if __name__ == "__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:]))
