"""Read-only context inspector. Its provider reopens the current M05 package under source authority."""
from hashlib import sha256
from contextlib import closing
import json
import sqlite3

from eaief.ui import Stale


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def source_index(packet):
    result = {}
    for item in packet["documents"]:
        ref = item["source_ref"]
        key = (ref["tenant"], ref["kind"], ref["id"])
        if key in result:
            raise ValueError("Ambiguous source in context")
        result[key] = (ref["revision"], item["semantic_sha256"])
    return result


def project(chain):
    latest = chain.get("v2") or chain.get("v1")
    if latest is None:
        return dict(state="partial", reason="Waiting for the current source to produce context", metrics={"input_tokens": {"observation": "unobservable"}})
    current, ref = latest["context"], latest["reference"]
    if (ref["tenant"] != current["tenant"] or ref["revision"] != current["revision"]
            or chain["task_id"] != current["task_id"]):
        raise ValueError("Context identity mismatch")
    selected = {canonical(row["ref"]): row["decision"] for row in current["selection_log"]}
    sources = []
    for doc in latest["documents"]:
        src = doc["source_ref"]
        if src["tenant"] != ref["tenant"] or doc["evidence_ref"]["tenant"] != ref["tenant"]:
            raise ValueError("Source tenant mismatch")
        sources.append(dict(source=src, evidence=doc["evidence_ref"], kind=doc["kind"], unit=doc["unit"],
                            hard=selected[canonical(src)] == "pinned", digest=doc["source_sha256"]))
    previous = chain.get("v1") if chain.get("v2") else None
    if previous and (current["previous_revision"] != previous["reference"]["revision"]
                     or any(previous["reference"][k] != ref[k] for k in ("tenant", "kind", "id"))):
        raise ValueError("Context history mismatch")
    old = source_index(previous) if previous else {}
    new = source_index(latest)
    changes = dict(previous=current["previous_revision"], current=ref["revision"],
                   added=len(new.keys()-old.keys()), removed=len(old.keys()-new.keys()),
                   replaced=sum(new[k] != old[k] for k in new.keys() & old.keys()))
    receipt = latest.get("receipt") or {}
    observed = receipt.get("observed")
    metric = {"observation": "unobservable"}
    if observed:
        body = observed["body"]
        pin = sha256(canonical(body)).hexdigest()
        if (pin != observed["sha256"] or pin != receipt["body_sha256"] or pin not in chain["receipts"]
                or observed["task"] != current["task_id"] or observed["strategy"] != current["compression"]["strategy"]
                or not isinstance(body["prompt"],list) or len(body["prompt"]) != receipt["input_tokens"]):
            raise ValueError("Token count does not match the current receiver receipt")
        metric = dict(observation="actual", count=len(body["prompt"]), receipt=pin)
    elif type(latest.get("estimated_input_tokens")) is int and latest["estimated_input_tokens"]>=0:
        metric = dict(observation="estimate", count=latest["estimated_input_tokens"])
    return dict(state="ready", reference=ref, policy_epoch=current["policy_epoch"], budget=current["budget"],
                hard_atoms=[row for row in sources if row["hard"]], sources=sources, changes=changes,
                metrics={"input_tokens":metric, "generated_tokens":{"observation":"unobservable"},
                         "cost":{"observation":"unobservable"}})


class ContextInspector:
    descriptor = dict(id="U04",title="Context Inspector",
                      columns={"summary":"Observation summary"},
                      actions={"inspect":"View current context","version_diff":"Review source deletions, replacements and additions"},
                      parameters={"inspect":{}, "version_diff":{}})

    def __init__(self, authorized_tasks, read_current, versions):
        self.authorized_tasks = authorized_tasks
        self.read_current = read_current
        self.versions = versions
        with closing(sqlite3.connect(versions)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS inspector_versions(
                revision INTEGER PRIMARY KEY, binding TEXT UNIQUE NOT NULL)""")

    def _tasks(self, principal):
        if principal.get("role") not in {"requester", "auditor"}:
            raise PermissionError("Inspector role required")
        return self.authorized_tasks(principal)

    def _row(self, principal, key):
        grants = self._tasks(principal)
        if key not in grants:
            raise PermissionError("Current task access required")
        chain = self.read_current(principal, key)
        if chain["task_id"] != key:
            raise ValueError("Current source returned another task")
        summary = project(chain)
        ref = summary.get("reference")
        if ref and ref["tenant"] != principal["tenant"]:
            raise PermissionError("Different tenant")
        if self._tasks(principal).get(key) != grants[key]:
            raise PermissionError("Inspector scope changed")
        # Different source snapshots can both carry native context revision two.
        # Actions address the observed projection and grant together, across restarts.
        pin = sha256(canonical([principal,key,grants[key],chain.get("source_sha256"),summary])).hexdigest()
        with closing(sqlite3.connect(self.versions)) as db, db:
            db.execute("INSERT OR IGNORE INTO inspector_versions(binding) VALUES(?)",(pin,))
            revision, = db.execute("SELECT revision FROM inspector_versions WHERE binding=?",(pin,)).fetchone()
        return dict(id=key,revision=revision,state=summary["state"],summary=summary)

    def list(self, principal):
        return [self._row(principal,key) for key in sorted(self._tasks(principal))]

    def execute(self, principal, operation, key, revision, parameters):
        if operation not in self.descriptor["actions"] or parameters:
            raise ValueError("Expected a read-only context command")
        row = self._row(principal,key)
        if row["revision"] != revision:
            raise Stale("Refresh current context")
        if operation == "version_diff" and row["state"] == "ready":
            row["summary"] = row["summary"]["changes"]
        return row
