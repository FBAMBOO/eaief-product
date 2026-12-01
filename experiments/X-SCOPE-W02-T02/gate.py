"""Isolated source-side approval experiment. All actors and source effects are synthetic."""
import hashlib
import sqlite3

from cryptography.exceptions import InvalidSignature
import rfc8785


def digest(value):
    return hashlib.sha256(rfc8785.dumps(value)).hexdigest()


def preflight(keys, body, request_sig, approval, approval_sig, dispatch_sig, now):
    if (not isinstance(body, dict) or not isinstance(approval, dict)
            or set(body) != {"operation", "tenant", "subject", "target", "environment", "revision", "epoch", "purpose", "effect", "params"}
            or set(approval) != {"request", "expires", "from", "signer", "subject", "delegate", "max_quantity"}
            or not isinstance(body["params"], dict)
            or not all(isinstance(body[field], str) and body[field] for field in (
                "operation", "tenant", "subject", "target", "environment", "purpose", "effect"))
            or not all(type(value) is int for value in (
                now, approval["max_quantity"], approval["from"], approval["expires"], body["revision"], body["epoch"]))):
        return False
    claim = digest(body)
    try:
        keys["requester"].verify(request_sig, rfc8785.dumps(body))
        keys["approver"].verify(approval_sig, rfc8785.dumps(approval))
        keys["executor"].verify(dispatch_sig, rfc8785.dumps({"approval": digest(approval), "request": claim}))
    except (InvalidSignature, ValueError):
        return False
    return (approval["request"] == claim and approval["from"] <= now < approval["expires"]
            and approval["signer"] == "approver" and approval["subject"] == body["subject"] == "requester"
            and approval["delegate"] == "executor" and body["environment"] == "isolated-sim"
            and body["purpose"] == "bounded-test" and body["effect"] == "append-marker"
            and body["params"].keys() == {"quantity"} and type(body["params"]["quantity"]) is int
            and 0 < body["params"]["quantity"] <= approval["max_quantity"] <= 10)


def execute(path, keys, body, request_sig, approval, approval_sig, dispatch_sig, *, now):
    """Commit only once, after producer, approver, delegate and source state checks."""
    claim = digest(body)
    source = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        source.execute("BEGIN IMMEDIATE")
        result = "denied"
        permitted = preflight(keys, body, request_sig, approval, approval_sig, dispatch_sig, now)
        if permitted:
            state = source.execute("SELECT epoch,rev,enabled FROM policy WHERE tenant=? AND endpoint=?",
                                   (body["tenant"], body["target"])).fetchone()
            permitted = state == (body["epoch"], body["revision"], 1)
        if permitted:
            added = source.execute("INSERT INTO effect VALUES(?,?,?) ON CONFLICT DO NOTHING",
                                   (body["operation"], claim, digest(approval))).rowcount
            if added:
                result = "committed"
            elif source.execute("SELECT digest, approval FROM effect WHERE op=?", (body["operation"],)).fetchone() == (claim, digest(approval)):
                result = "already-committed"
        operation = body.get("operation") if isinstance(body, dict) else None
        source.execute("INSERT INTO audit(op,digest,disposition) VALUES(?,?,?)",
                       (operation if isinstance(operation, str) else "invalid-" + claim, claim, result))
        source.commit()
        return result
    except sqlite3.OperationalError:
        source.rollback()
        return "unavailable"
    finally:
        source.close()
