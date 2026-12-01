"""Isolated CAP-04 candidate for the registered workspace impact operation, with no action port."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from eaief.ui import Stale


def units(value):
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError("Expected nonnegative whole operating units")
    return value


def unmet(row):
    return max(0, units(row["demand"]) - units(row["capacity"]))


def compare(source):
    if source["policy"]["allowed"] != "read-only comparison":
        raise PermissionError("Read-only comparison has no grant")
    unit = source.get("unit")
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("A comparison requires a named operating unit")
    gap = unmet(source["baseline"])
    budget = source.get("budget")
    if budget is not None:
        budget = units(budget)
    options = {}
    for row in source["options"]:
        key = row["id"]
        if not isinstance(key, str) or not key.strip() or key in options:
            raise ValueError("Each alternative needs a distinct source identifier")
        count = units(row["units"])
        cost = units(count * units(row["unit_cost"]))
        capacity = units(count * units(row["unit_capacity"]))
        options[key] = dict(cost=cost, extra_capacity=capacity, remaining_unmet=max(0, gap-capacity),
                            feasible=None if budget is None else cost <= budget)
    if len(options) < 2:
        raise ValueError("A comparison requires at least two alternatives")
    other = source.get("counterevidence")
    return dict(initial_unmet=gap, options=options, budget=budget,
                counterevidence_unmet=unmet(other) if other is not None else None,
                causal_claim="unsupported", gaps=[k for k,v in (("budget",budget),("counterevidence",other)) if v is None],
                state="pending_human_decision", unit=unit)


class ResourceDecisionView:
    descriptor = dict(id="U05", title="resource adjustment recommendation", columns={"scope":"fixed source","summary":"Status"},
                      actions={"impact":"compare alternative solutions"}, parameters={"impact":{}})

    def __init__(self, tasks, source):
        self.tasks = tasks
        self.source = source.resolve().as_uri() + "?mode=ro"

    def list(self, principal):
        return [dict(id=t["id"], revision=t["revision"], state=t["state"], scope=t["scope"], summary="to be compared")
                for t in self.tasks.list(principal) if t["scope"].startswith("CAP-04/sha256:")]

    def execute(self, principal, operation, record_id, revision, parameters):
        if operation != "impact" or parameters != {}:
            raise PermissionError("Only a read-only comparison is registered")
        actor = self.tasks._actor(principal)
        with self.tasks.ledger._tx() as (ledger, _), closing(sqlite3.connect(self.source,uri=True)) as db:
            task = ledger.execute("""SELECT w.prompt,w.scope,s.revision,s.state FROM workspace_tasks w
                       JOIN steps s ON w.id=s.id WHERE (w.tenant,w.owner,w.record)=(?,?,?)""",
                       (principal["tenant"],actor,record_id)).fetchone()
            if not task:
                raise PermissionError("Task unavailable")
            if task["revision"] != revision or task["state"] != "ready":
                raise Stale("Refresh the task")
            row = db.execute("""SELECT body FROM current_sources WHERE (tenant,actor,task)=(?,?,?) AND enabled=1""",
                             (principal["tenant"], actor, record_id)).fetchone()
            if not row:
                raise PermissionError("No current source grant")
            raw = row[0]
            pin = sha256(raw).hexdigest()
            if "CAP-04/sha256:"+pin != task["scope"]:
                raise Stale("Source changed; review the new revision")
            doc = json.loads(raw)
            if doc["tenant"] != principal["tenant"]:
                raise PermissionError("Source tenant mismatch")
            return dict(summary=dict(task=record_id,revision=revision,prompt_sha256=sha256(task["prompt"].encode()).hexdigest(),
                                     source_sha256=pin,**compare(doc)))
