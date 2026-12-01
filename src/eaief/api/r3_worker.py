"""Locked stdio authority for local synthetic create_task and get_operations."""
from contextlib import closing
from hashlib import sha256
from http import HTTPStatus
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from uuid import uuid4


def error(status, code):
    return [status, {"type":"about:blank", "title":HTTPStatus(status).phrase, "status":status,
                     "detail":"Local operation rejected", "instance":"/sim/problem", "code":code,
                     "trace_id":uuid4().hex, "retryable":False}]


def main():
    if sys.implementation.cache_tag != "cpython-314" or sys.version_info[:3] != (3, 14, 10) or sys.maxsize != 2**63-1:
        raise ValueError("RUNTIME_MISMATCH")
    here = Path(__file__).resolve().parent
    sys.addaudithook(runpy.run_path(str(here / "offline_port.py"))["enforce_offline"])
    packages, permissions_path, state = map(Path, sys.argv[1:])
    sys.path.insert(0, str(packages))
    from jsonschema import Draft202012Validator, FormatChecker, ValidationError
    import rfc8785
    definitions = json.loads((here / "schema.json").read_bytes())["$defs"]
    validators = {name:Draft202012Validator({"$defs":definitions, "$ref":"#/$defs/"+name}, format_checker=FormatChecker())
                  for name in ("Cmd_create_task", "Operation")}
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate member")
        return value

    def handle(request, db):
        grants = json.loads(permissions_path.read_bytes())
        if grants.get("environment") != "SIM":
            return error(403, "DENIED")
        actor = grants["sessions"].get(request["token"])
        if not actor:
            return error(401, "UNAUTHENTICATED")
        if request["wire"] != "2.0.0-rc.2":
            return error(422, "UNSUPPORTED_CONTRACT")
        tenant, principal = actor["tenant"], actor["principal"]
        method, path = request["method"], request["path"]
        if method == "GET" and path.startswith("/v2/operations/") and path.count("/") == 3:
            if not actor.get("read_operation"):
                return error(403, "DENIED")
            row = db.execute("select response from operation where tenant=? and principal=? and id=?",
                             (tenant, principal, path.rsplit("/",1)[1])).fetchone()
            return [200, json.loads(row[0])] if row else error(404, "HIDDEN")
        if (method, path) != ("POST", "/v2/tasks"):
            return error(404, "HIDDEN")
        if actor.get("role") != "requester" or not actor.get("create_scopes"):
            return error(403, "DENIED")
        key = request["key"]
        if not isinstance(key, str) or not 1 <= len(key) <= 256:
            return error(400, "INVALID_IDEMPOTENCY_KEY")
        try:
            body = json.loads(request["body"], object_pairs_hook=unique)
            fingerprint = sha256(rfc8785.dumps(body)).hexdigest()
            validators["Cmd_create_task"].validate(body)
        except ValidationError:
            return error(422, "INVALID_SCHEMA")
        except (UnicodeError, ValueError, RecursionError):
            return error(400, "INVALID_JSON")
        if body["environment"] != body["scope"]["environment"]:
            return error(422, "ENVIRONMENT_MISMATCH")
        if body["environment"] != "SIM" or body["scope"] not in actor["create_scopes"]:
            return error(403, "SCOPE_DENIED")
        # Transactions bind replays across requests, workers and restarts. No execution dispatcher runs here.
        with db:
            db.execute("begin immediate")
            existing = db.execute("select fingerprint,response from operation where tenant=? and principal=? and idem=?",
                                  (tenant, principal, key)).fetchone()
            if existing:
                return [202, json.loads(existing[1])] if existing[0] == fingerprint else error(409, "IDEMPOTENCY_CONFLICT")
            op = uuid4().hex
            result = dict(operation_id=op, tenant=tenant, producer_ref=tenant+":M12", revision=1, state="queued",
                          status_url="/v2/operations/"+op, trace_id=op, task_id=None, result_ref=None, problem=None)
            validators["Operation"].validate(result)
            db.execute("insert into operation values(?,?,?,?,?,?)", (op, tenant, principal, key, fingerprint, json.dumps(result)))
            db.execute("insert into outbox values(?,?,?)", (op, tenant, "create_task"))
        return [202, result]

    with closing(sqlite3.connect(state, timeout=5)) as db:
        db.executescript("""
            create table if not exists operation(id text primary key, tenant text not null, principal text not null,
                idem text not null, fingerprint text not null, response text not null, unique(tenant, principal, idem));
            create table if not exists outbox(id text primary key, tenant text not null, command text not null);
        """)
        print(json.dumps({"ready":"r3-local-stdio-v1", "abi":sys.implementation.cache_tag}), flush=True)
        for raw in sys.stdin.buffer:
            try:
                request = json.loads(raw)
                if request == {"shutdown":True}:
                    return
                result = handle(request, db)
            except (OSError, KeyError, TypeError, ValueError, sqlite3.Error):
                result = error(503, "LOCAL_AUTHORITY_UNAVAILABLE")
            print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
