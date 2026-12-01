"""Compare a previously delivered ContextPackage with the current authorized revision."""
from contextlib import closing
import json
import sqlite3


def compare(context_service, previous_ref, previous_package, current_ref):
    current=context_service.reopen(current_ref)["context"]
    if (not isinstance(previous_ref,dict) or set(previous_ref)!=set(current_ref)
            or any(previous_ref[k]!=current_ref[k] for k in ("tenant","kind","id"))
            or type(previous_ref["revision"]) is not int or previous_ref["revision"]>=current_ref["revision"]):
        raise ValueError("Expected an earlier revision of the same context")
    with closing(sqlite3.connect(context_service.database)) as db:
        stored=db.execute("SELECT package FROM contexts WHERE tenant=? AND actor=? AND id=? AND revision=?",
                          (current["tenant"],current["subject_ref"],current_ref["id"],previous_ref["revision"])).fetchone()
    if not stored or json.loads(stored[0])!=previous_package:
        raise PermissionError("The supplied former package does not resolve for this actor")
    # Old identities are already present in the caller's prior package. No old
    # source content is fetched or returned when permissions or sources change.
    changed=[]
    for field in ("information_refs","evidence_refs","pinned_refs","unresolved_gap_refs","policy_decision_refs"):
        old={(r["kind"],r["id"]):r for r in previous_package[field]}
        new={(r["kind"],r["id"]):r for r in current[field]}
        for k in sorted(old.keys()|new.keys()):
            if old.get(k)==new.get(k):
                continue
            reason=("version_replaced" if k in old and k in new else
                    "no_longer_selected" if k in old else "newly_selected")
            changed.append(dict(collection=field,reason=reason,previous=old.get(k),current=new.get(k)))
    if context_service.reopen(current_ref)["context"]!=current:
        raise PermissionError("The current scope changed during comparison")
    return dict(task=current["task_id"],previous=previous_ref,current=current_ref,changes=changed,
                selection=current["selection_log"],invalidators=current["invalidators"])
