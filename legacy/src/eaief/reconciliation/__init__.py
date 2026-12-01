"""Reconcile local operation intents against the independent conditional-source ledger."""
from contextlib import closing, contextmanager
import json
import sqlite3

import psycopg
import rfc8785

from eaief.execution import pin, typed


class Reconciler:
    def __init__(self, broker):
        self.broker = broker
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_cases(
                tenant TEXT, intent TEXT, request BLOB NOT NULL, owner TEXT NOT NULL,
                state TEXT NOT NULL, created INTEGER NOT NULL, unresolved_since INTEGER,
                PRIMARY KEY(tenant,intent))""")
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_events(
                seq INTEGER PRIMARY KEY, tenant TEXT, intent TEXT, state TEXT, at INTEGER, evidence BLOB)""")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.broker.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _load(self, db, tenant, intent):
        actor = self.broker.source.identity(tenant)
        case = db.execute("SELECT request,owner,state,created,unresolved_since FROM recovery_cases WHERE tenant=? AND intent=?",
                          (tenant, intent)).fetchone()
        if not case:
            raise KeyError("Unknown scoped intent")
        q = json.loads(case[0])
        if actor != case[1]:
            raise PermissionError("Different current source principal")
        self.broker.source.can_read(tenant, q["target"], actor)
        return q, case

    def _set(self, db, q, state, evidence):
        now = int(self.broker.clock())
        keys = (q["tenant"], q["intent"])
        pending = state in {"in_flight", "unknown_effect", "partial_effect", "compensation_failed"}
        db.execute("""UPDATE recovery_cases SET state=?,unresolved_since=CASE
            WHEN ? THEN coalesce(unresolved_since,?) ELSE NULL END WHERE tenant=? AND intent=?""",
            (state, pending, now, *keys))
        db.execute("INSERT INTO recovery_events(tenant,intent,state,at,evidence) VALUES(?,?,?,?,?)",
                   (*keys, state, now, rfc8785.dumps(evidence)))
        return state

    def prepare(self, q):
        typed(q)
        with self.transaction() as db:
            actor = self.broker.source.identity(q["tenant"])
            if actor != q["actor"]:
                raise PermissionError("Different source operator")
            self.broker.source.can_read(q["tenant"], q["target"], actor)
            row = db.execute("SELECT 1 FROM recovery_cases WHERE tenant=? AND intent=?", (q["tenant"], q["intent"])).fetchone()
            if row:
                old, case = self._load(db, q["tenant"], q["intent"])
                if pin(old) != pin(q):
                    raise ValueError("Intent already linked to a different request")
                return case[2]
            db.execute("INSERT INTO recovery_cases VALUES(?,?,?,?,?,?,NULL)",
                       (q["tenant"], q["intent"], rfc8785.dumps(q), actor, "prepared", int(self.broker.clock())))
            return self._set(db, q, "prepared", {"source_request": pin(q)})

    def status(self, tenant, intent):
        with self.transaction() as db:
            q, case = self._load(db, tenant, intent)
            rows = db.execute("SELECT seq,state,at FROM recovery_events WHERE tenant=? AND intent=? ORDER BY seq",
                              (tenant, intent)).fetchall()
            return dict(tenant=tenant, intent=intent, target=q["target"], owner=case[1], state=case[2],
                        revision=rows[-1][0], source_sha256=pin(q), compensation_for=q.get("compensates"),
                        age_seconds=0 if case[4] is None else max(0,int(self.broker.clock())-case[4]),
                        phases=[dict(revision=n,state=s,at=t) for n,s,t in rows])

    def dispatch(self, tenant, intent, validation_ref, proof):
        with self.transaction() as db:
            q, case = self._load(db, tenant, intent)
            if case[2] not in ("prepared", "proved_absent"):
                return case[2]
            self._set(db, q, "in_flight", {"source_request": pin(q)})
        try:
            state = self.broker.submit(q, validation_ref, proof)
        except (ValueError, PermissionError, OSError, psycopg.Error):
            state = "unknown_effect"
        # An independent checker can have already witnessed the actual receipt.
        with self.transaction() as db:
            _, case = self._load(db, tenant, intent)
            if case[2] in ("in_flight", "unknown_effect"):
                self._set(db,q,"unknown_effect",{"broker_reply":state})
        return self.reconcile(tenant, intent)

    def reconcile(self, tenant, intent):
        try:
            broker_status = self.broker.readback(tenant, intent)
        except (OSError, psycopg.Error):
            broker_status = None
            source_available = False
        else:
            source_available = True
        with self.transaction() as db:
            q, case = self._load(db, tenant, intent)
            if case[2] == "verified":
                return "verified"
            try:
                if not source_available:
                    raise OSError("Source observer unavailable")
                native = self.broker.source.witness(q)
            except (OSError, psycopg.Error):
                return self._set(db,q,"unknown_effect",{"source_read":"unavailable"})
            receipt = native["receipt"]
            source = native["source"]
            marker = [pin(q), q["value"], q["revision"] + 1]
            if receipt == marker and source[:2] == marker[1:]:
                state = "verified" if broker_status and broker_status["state"] == "verified" else "partial_effect"
            elif receipt is not None or source[1] != q["revision"]:
                state = "partial_effect"
            elif broker_status and broker_status["state"] == "denied":
                state = "compensation_failed" if q["operation"] == "compensate" else "denied"
            elif broker_status is None and not db.execute(
                    "SELECT 1 FROM recovery_events WHERE tenant=? AND intent=? AND state='in_flight' LIMIT 1",
                    (tenant,intent)).fetchone():
                state = "proved_absent"
            else:
                state = "unknown_effect"
            return self._set(db,q,state,{"witness":native, "broker_state":broker_status and broker_status["state"]})

    def compensate(self, original_tenant, original_intent, q, validation_ref, proof):
        typed(q)
        with self.transaction() as db:
            original, case = self._load(db,original_tenant,original_intent)
            if (q["operation"] != "compensate" or q["compensates"] != original_intent
                    or q["tenant"] != original_tenant or q["target"] != original["target"]
                    or case[2] not in ("verified","partial_effect")):
                raise ValueError("Compensation requires an independently witnessed original and its own source intent")
        self.prepare(q)
        return self.dispatch(q["tenant"],q["intent"],validation_ref,proof)

