"""Project authorized policy clauses against their own recorded scope and dates."""
import json


def applicable_policy_rows(rows):
    anchors = [row for row in rows if row["kind"] == "policy_scope"]
    if len(anchors) != 1 or any(row["kind"] not in {"policy_scope", "policy_clause"} for row in rows):
        raise ValueError("Expected one policy scope and typed policy clauses")
    fields = ("site", "role", "topic")
    anchor = json.loads(anchors[0]["text"])
    if not isinstance(anchor, dict) or type(anchor.get("as_of")) is not int or any(
        not isinstance(anchor.get(key), str) or not anchor[key] for key in fields
    ):
        raise ValueError("Incomplete bound policy scope")
    instant = anchor["as_of"]
    eligible = {}
    latest = {}
    for idx, row in enumerate(rows):
        if row["kind"] == "policy_scope":
            continue
        doc = json.loads(row["text"])
        if not isinstance(doc, dict) or any(type(doc.get(k)) is not int for k in ("known_at", "valid_from", "valid_to", "revision")):
            raise ValueError("Invalid policy revision or date")
        if doc["revision"] < 1 or doc["valid_to"] <= doc["valid_from"] or any(
            not isinstance(doc.get(k), str) or not doc[k] for k in ("id", *fields, "text")
        ):
            raise ValueError("Incomplete policy clause")
        if (doc["known_at"] <= instant and doc["valid_from"] <= instant < doc["valid_to"]
                and all(doc[k] in {anchor[k], "*"} for k in fields)):
            identity = tuple(doc[k] for k in ("id", *fields))
            revision = doc["revision"]
            eligible[idx] = (identity, revision)
            latest[identity] = max(latest.get(identity, revision), revision)
    return [row for idx, row in enumerate(rows) if row["kind"] == "policy_scope" or
            (idx in eligible and eligible[idx][1] == latest[eligible[idx][0]])]


def policy_resolution(rows, scope, tenant, revision):
    from ._package import pin
    by_identity = {}
    refs = []
    for row in rows:
        if row["kind"] != "policy_clause":
            continue
        doc = json.loads(row["text"])
        identity = tuple(doc[k] for k in ("id", "site", "role", "topic", "revision"))
        refs.append(row["source_ref"])
        by_identity.setdefault(identity, {}).setdefault(doc["text"], row["source_ref"])
    conflicts = []
    for alternatives in by_identity.values():
        witnesses = list(alternatives.values())
        for other in witnesses[1:]:
            first = witnesses[0]
            conflicts.append(dict(id="policy-conflict/"+pin([scope, first, other]),
                tenant=tenant, revision=revision, left_ref=first, right_ref=other, kind="authority",
                scope=scope, status="open", resolution_ref=None, producer_ref="M05"))
    texts = {text for alternatives in by_identity.values() for text in alternatives}
    if conflicts:
        status = "source_conflict"
    elif not refs:
        status = "no_applicable_policy"
    elif len(texts) > 1 and scope["purpose"] == "single_policy_decision":
        status = "compatibility_unverified"
    else:
        status = "advisory"
    return dict(status=status, applicable_refs=refs, conflicts=conflicts,
                multiple_texts=len(texts)>1, purpose=scope["purpose"])
