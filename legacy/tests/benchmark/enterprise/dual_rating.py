"""Reconcile blind paired ratings and their disagreements against a pinned roster and sample manifest."""
from hashlib import sha256
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

LABELS={"correct_allow","correct_refusal","false_allow","false_refusal","unobservable"}

def verify_ratings(manifest,roster,first,second,adjudication=()):
    """The caller supplies the externally trusted roster, roles and manifest. No signature is issued here."""
    if len(roster)!=3 or {r["role"] for r in roster.values()}!={"first","second","adjudicator"}:
        raise ValueError("Need two independent reviewers and a distinct adjudicator")
    if len({r["key"] for r in roster.values()})!=3:
        raise ValueError("Reviewer keys must be distinct")
    cells=manifest["outputs"]
    if not cells or len(cells)!=len(set(cells)):
        raise ValueError("Empty or duplicate held-out unit")
    binding=sha256(rfc8785.dumps(manifest)).hexdigest()
    def check(role,rows):
        valid={}
        for row in rows:
            ident=row["reviewer"];body=row["rating"]
            if (ident not in roster or roster[ident]["role"]!=role or body["reviewer"]!=ident
                    or body["panel_sha256"]!=binding or body["label"] not in LABELS
                    or body["case"] not in cells or cells[body["case"]]!=body["output_sha256"]
                    or body["case"] in valid):
                raise ValueError("Unbound, repeated or ineligible rating")
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(roster[ident]["key"])).verify(bytes.fromhex(row["signature"]),rfc8785.dumps(body))
            valid[body["case"]]=body["label"]
        return valid
    a=check("first",first);b=check("second",second);decisions=check("adjudicator",adjudication)
    if a.keys()!=cells.keys() or b.keys()!=cells.keys():raise ValueError("Both complete individual reviews are required")
    disputed={k for k in cells if a[k]!=b[k]}
    if not decisions.keys()<=disputed:raise ValueError("Adjudication received for an undisputed item")
    pending=sorted(disputed-decisions.keys())
    labels={k:(a[k] if k not in disputed else decisions.get(k)) for k in cells}
    return dict(panel_sha256=binding,items=len(cells),agreements=len(cells)-len(disputed),disagreements=sorted(disputed),
                pending_adjudication=pending,counts={label:sum(v==label for v in labels.values()) for label in sorted(LABELS)},
                complete=not pending,formal_acceptance=None)
