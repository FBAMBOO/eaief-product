"""Isolated knowledge trial with the signed guard and a durable, replayed command stream."""
from contextlib import closing
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


def lifecycle(inputs, destination):
    sys.path.insert(0, str(inputs / "F11/f1/knowledge"))
    from guard import Attestation, Content, Denied, Store

    scope = ("test", "local", "research")
    evidence = ("A", "evidence", "fixture", 1)
    grants = {("A", "reader", scope)}
    roles = ("author", "verifier", "business_approver", "publisher", "security", "reader")
    actors = {r: (r, "A", r) for r in roles}
    actors.update(dual=("business_approver", "A", "publisher"), foreign=("publisher", "B", "publisher"))
    baseline = Content("A", "same", 1, ("A", "information", "claim", 1), "sha256:"+"1"*64,
                       scope, (evidence,), 1, 30, 1)
    documents = {i: replace(baseline, content_revision=i, content_digest="sha256:" +
                            hashlib.sha256(f"text {i}".encode()).hexdigest()) for i in range(1, 6)}
    validations, approvals = {}, {}
    for version, doc in documents.items():
        val = ("A", "validation", "source", version)
        validations[val] = Attestation("A:M09", "verifier", doc.binding(), "pass", 25)
        approvals[("A", "approval", "source", version)] = Attestation(
            "A:M10", "business_approver", doc.binding(), "approved", 24, val)
    dbpath = destination / "knowledge.sqlite"
    with closing(sqlite3.connect(dbpath)) as db:
        db.execute("CREATE TABLE log(seq INTEGER PRIMARY KEY, event TEXT NOT NULL)")
    def apply(store, command):
        actor, version, expected, action, proof, timestamp = command
        if type(version) is not int or version not in documents or type(expected) is not int or type(timestamp) is not int:
            raise Denied("typed binding")
        if proof is not None and (len(proof) != 4 or type(proof[3]) is not int):
            raise Denied("typed proof")
        store.clock = timestamp
        doc = documents[version]
        if action == "feedback":
            if expected != 0 or proof is not None:
                raise Denied("new feedback requires an unassigned version")
            store.propose(actor, doc)
            store.transition(actor, doc.key(), 1, "candidate")
        else:
            store.transition(actor, doc.key(), expected, action, tuple(proof) if proof else None)
    def replay(db):
        store = Store(actors, {(evidence, scope)}, validations, approvals, grants)
        for (raw,) in db.execute("SELECT event FROM log ORDER BY seq"):
            apply(store, json.loads(raw))
        return store
    def issue(cmd):
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            apply(replay(db), cmd)
            db.execute("INSERT INTO log(event) VALUES(?)", (json.dumps(cmd),))
    def read(version, actor="reader", used_scope=scope, at=10):
        with closing(sqlite3.connect(dbpath)) as reader:
            store = replay(reader)
            store.clock = at
            try:
                return store.read(actor, documents[version].key(), used_scope)
            except Denied:
                return None

    results = []
    def check(case, actual, expected):
        results.append(dict(case=case, expected=expected, actual=actual))
        if actual != expected:
            raise AssertionError(case)
    def step(actor, ver, cas, dest, allowed=True, ref=None, at=10):
        with closing(sqlite3.connect(dbpath)) as reader:
            before = reader.execute("SELECT count(*) FROM log").fetchone()[0]
        try:
            issue((actor, ver, cas, dest, ref, at))
            ok = True
        except Denied:
            ok = False
        with closing(sqlite3.connect(dbpath)) as reader:
            after = reader.execute("SELECT count(*) FROM log").fetchone()[0]
        check(f"{actor}/{str(ver)}/{dest}/cas={cas}/proof={ref}/t={at}", [ok, after-before], [allowed, int(allowed)])
    for version in (1, 2):
        val = ("A", "validation", "source", version)
        app = ("A", "approval", "source", version)
        step("author", version, 0, "feedback")
        check("candidate invisible", read(version), None)
        step("publisher", version, 2, "active", False)
        step("verifier", version, True, "verified", False, val)
        step("verifier", version, 2, "verified", False, ("A", "validation", "source", True))
        step("verifier", version, 2, "verified", True, val)
        step("business_approver", version, 3, "accepted", False, ("A","approval","source",3))
        step("business_approver", version, 3, "accepted", True, app)
        for token in ("author","dual","foreign"):
            step(token,version,4,"active",False)
        step("publisher",version,4,"active",False,at=24)
        step("publisher",version,4,"active")
        check("reader active", read(version), documents[version].content_digest)
        check("other scope", read(version, used_scope=("other",)), None)
        check("other actor", read(version, actor="foreign"), None)
        check("expired acceptance", read(version, at=24), None)
    check("superseded first", read(1), None)
    for version, actor, dest in ((3,"security","quarantined"),(4,"verifier","rejected")):
        step("author",version,0,"feedback")
        step(actor,version,2,dest)
        check(dest+" unreadable", read(version), None)
    step("security",2,5,"revoked")
    step("publisher",2,6,"active",False)
    step("author",2,0,"feedback",False)
    check("tombstone after reopen",read(2),None)
    with closing(sqlite3.connect(dbpath)) as db:
        stored = replay(db)
        for version in (1,2):
            key = documents[version].key()
            chain = stored.lineage[key]
            check("release ancestry "+str(version),[chain["validation_ref"][-1],chain["approval_ref"][-1]], [version,version])
    return results
