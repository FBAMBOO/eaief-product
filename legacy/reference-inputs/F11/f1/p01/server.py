"""Isolated acceptance boundary. The SIM store never dispatches jobs or contacts a source."""
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
import rfc8785
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[2]
WIRE = "2.0.0-rc.2"
def document(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))

DEFS = document("contracts/eaief.v2.schema.json")["$defs"]
COMMANDS = {p["operation_id"]: p for p in document("contracts/command_permissions.json")}
ROUTES = [(name, re.compile(row["path"].replace("{id}", "(?P<target>[A-Za-z0-9_.:-]+)")))
          for name, row in COMMANDS.items()]
PRODUCERS = document("contracts/trusted_producers.json")
TYPES = {x["type_id"]: x for x in document("contracts/type_registry.json")}
EVENTS = {x["type"]: x for x in document("contracts/event_catalog.json")["events"]}

@lru_cache(maxsize=None)
def validator(name):
    return Draft202012Validator({"$defs": DEFS, "$ref": "#/$defs/" + name},
                                format_checker=FormatChecker())

class Deny(Exception):
    def __init__(self, code, status=422):
        self.code, self.status = code, status

def digest(value):
    return "sha256:" + sha256(rfc8785.dumps(value)).hexdigest()

def load_wire(raw):
    def no_duplicates(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise Deny("DUPLICATE_MEMBER", 400)
        return result
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
        rfc8785.dumps(value)  # Reject nonfinite values, unsafe integers and lone surrogates.
        return value
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Deny("INVALID_JSON", 400) from exc

def walk_refs(node):
    if isinstance(node, list):
        for item in node:
            yield from walk_refs(item)
    if isinstance(node, dict):
        if {"tenant", "kind", "id", "revision"} <= node.keys():
            yield node
        for item in node.values():
            yield from walk_refs(item)

def ref_key(r):
    return (r["tenant"], r["kind"], r["id"], r["revision"])

def checked(name, value):
    try:
        validator(name).validate(value)
    except (ValidationError, RecursionError) as exc:
        raise Deny("INVALID_SCHEMA") from exc

class Service:
    """Tokens, grants and content are injected by a SIM administrator, outside HTTP."""
    def __init__(self, db_file, identities, grants, refs, targets, scope_grants):
        self.db_file = db_file
        self.scope_grants = scope_grants
        self.identities, self.grants, self.refs = identities, grants, refs
        with closing(sqlite3.connect(db_file)) as db, db:
            db.executescript("""
              CREATE TABLE target(tenant, kind, id, rev INTEGER, requester, binding,
                                  PRIMARY KEY(tenant,kind,id));
              CREATE TABLE operation(tenant, principal, name, key, fingerprint, response,
                                     PRIMARY KEY(tenant,principal,name,key));
              CREATE TABLE outbox(id PRIMARY KEY, tenant, target, command);
              CREATE TABLE quarantine(import_id PRIMARY KEY, digest, observed_kind, reason);
            """)
            db.executemany("INSERT INTO target VALUES (?,?,?,?,?,?)", targets)

    def run(self, token, method, path, wire, key, etag, raw):
        if token not in self.identities:
            raise Deny("UNAUTHENTICATED", 401)
        tenant, principal, role = self.identities[token]
        if path.startswith("/v1/"):
            if method != "GET" or wire != "1.0" or path != "/v1/compatibility":
                raise Deny("LEGACY_READ_ONLY", 403)
            return 200, {"version": "1.0", "write_access": False, "migration": "quarantine"}
        if wire != WIRE:
            raise Deny("UNSUPPORTED_CONTRACT")
        if method == "GET" and path.startswith("/v2/operations/"):
            op_id = path.rsplit("/", 1)[-1]
            if ("read_operation", tenant, principal) not in self.grants:
                raise Deny("DENIED", 403)
            with closing(sqlite3.connect(self.db_file)) as db:
                row = db.execute("""SELECT response FROM operation
                                    WHERE tenant=? AND principal=? AND json_extract(response,'$.operation_id')=?""",
                                 (tenant, principal, op_id)).fetchone()
            if row is None:
                raise Deny("HIDDEN", 404)
            return 200, json.loads(row[0])
        if method != "POST" or not path.startswith("/v2/"):
            raise Deny("HIDDEN", 404)
        for name, route in ROUTES:
            match = route.fullmatch(path[3:])
            if match:
                break
        else:
            raise Deny("HIDDEN", 404)
        rule = COMMANDS[name]
        target = match.groupdict().get("target")
        if role not in rule["eligible_roles"] or (tenant, principal, name, target) not in self.grants:
            raise Deny("DENIED", 403)
        if not key or len(key) > 256:
            raise Deny("INVALID_IDEMPOTENCY_KEY", 400)
        if rule["requires_if_match"] and etag is None:
            raise Deny("PRECONDITION_REQUIRED", 428)
        body = load_wire(raw)
        checked("Cmd_" + name, body)
        def scopes(value):
            if isinstance(value, dict):
                if {"purpose","environment","constraints","domains","data_classes","resource_ids"} <= value.keys():
                    yield value
                for sub in value.values():
                    yield from scopes(sub)
            elif isinstance(value, list):
                for sub in value:
                    yield from scopes(sub)
        allowed_scopes = self.scope_grants.get((tenant, principal), set())
        if any(digest(scope) not in allowed_scopes for scope in scopes(body)):
            raise Deny("SCOPE_DENIED",403)
        if name == "create_task" and body["environment"] != body["scope"]["environment"]:
            raise Deny("ENVIRONMENT_MISMATCH")
        if name == "propose_plan":
            proposed = body["proposal"][body["proposal"]["kind"]]
            if proposed["task_id"] != target or proposed["scope"]["environment"] != proposed["environment"]:
                raise Deny("PLAN_SCOPE_OR_TASK")
        for r in walk_refs(body):
            readers = self.refs.get(ref_key(r), set())
            if r["tenant"] != tenant or principal not in readers:
                raise Deny("REFERENCE_HIDDEN", 403)
        if name == "propose_information":
            entry = TYPES.get(body["type"])
            if not entry or body["type_version"] != entry["schema_version"]:
                raise Deny("UNREGISTERED_TYPE")
            checked(entry["payload_schema"].split("/")[-1], body["content"])
        if name == "request_execution" and body["plan_ref"]["id"] != target:
            raise Deny("PLAN_RESOURCE_MISMATCH")
        fingerprint = digest({"path": path, "command": name, "version": wire, "etag": etag, "body": body})
        with closing(sqlite3.connect(self.db_file, timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            target_kind = path.split("/")[2]
            if target:
                row = db.execute("SELECT rev, requester, binding FROM target WHERE tenant=? AND kind=? AND id=?",
                                 (tenant, target_kind, target)).fetchone()
                if row is None:
                    raise Deny("HIDDEN", 404)
                if name == "decide_approval" and (principal == row[1] or body["binding_digest"] != row[2]):
                    raise Deny("APPROVAL_BINDING_OR_SEPARATION", 403)
            identity = (tenant, principal, name, key)
            old = db.execute("SELECT fingerprint, response FROM operation WHERE tenant=? AND principal=? AND name=? AND key=?",
                             identity).fetchone()
            if old is not None:
                if old[0] != fingerprint:
                    raise Deny("IDEMPOTENCY_CONFLICT", 409)
                return 202, json.loads(old[1])
            if target and etag != f'"{row[0]}"':
                raise Deny("STALE_REVISION", 412)
            if target:
                db.execute("UPDATE target SET rev=rev+1 WHERE tenant=? AND kind=? AND id=?",
                           (tenant, target_kind, target))
            op = uuid4().hex
            response = {"tenant": tenant, "producer_ref": tenant + ":M12", "revision": 1, "state": "queued",
                        "operation_id": op, "task_id": target if target_kind == "tasks" else None,
                        "status_url": "/v2/operations/" + op, "trace_id": op, "problem": None, "result_ref": None}
            checked("Operation", response)
            db.execute("INSERT INTO operation VALUES (?,?,?,?,?,?)", (*identity, fingerprint, json.dumps(response)))
            db.execute("INSERT INTO outbox VALUES (?,?,?,?)", (op, tenant, target, name))
            return 202, response

    def import_legacy(self, authenticated_importer, tenant, request_id, record):
        if authenticated_importer != tenant + ":M16":
            raise Deny("IMPORT_AUTHORITY", 403)
        # No caller-provided object becomes a v2 live row. Tenant assignment requires separate attestation.
        imported = digest({"tenant":tenant,"request":request_id,"record":record})
        with closing(sqlite3.connect(self.db_file)) as db, db:
            db.execute("INSERT OR IGNORE INTO quarantine VALUES (?,?,?,?)",
                       (imported, digest(record), str(record.get("type", "legacy")), "reconstruct evidence and authority"))
        return imported

    def wsgi(self, env, start_response):
        from http import HTTPStatus
        try:
            size = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 <= size <= 1048576:
                raise Deny("PAYLOAD_LIMIT", 400)
            token = env.get("HTTP_AUTHORIZATION", "")
            auth = token[7:] if token.startswith("Bearer ") else None
            code, result = self.run(auth, env["REQUEST_METHOD"], env["PATH_INFO"],
                                    env.get("HTTP_EAIEF_CONTRACT"), env.get("HTTP_IDEMPOTENCY_KEY"),
                                    env.get("HTTP_IF_MATCH"), env["wsgi.input"].read(size))
            media = "application/json"
        except Deny as exc:
            code = exc.status
            result = {"type":"about:blank", "title":HTTPStatus(code).phrase, "status":code, "detail":"SIM request rejected",
                      "instance":"/sim/problem", "code":exc.code, "trace_id":uuid4().hex, "retryable":False}
            media = "application/problem+json"
        headers = [("Content-Type", media)]
        if code == 202:
            headers.append(("Location", result["status_url"]))
        start_response(f"{code} {HTTPStatus(code).phrase}", headers)
        return [json.dumps(result, allow_nan=False).encode()]

