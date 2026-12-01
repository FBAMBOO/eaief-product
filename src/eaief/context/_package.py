"""Build and reopen immutable, scoped context references against a current source snapshot."""
from collections import Counter
import hashlib
import json
import re


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def pin(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def permitted(row,binding):
    return (row.get("approved") is True and row["tenant"]==binding["tenant"] and row["scope"]==binding["scope"]
            and row["valid_from"]<=binding["as_of"]<row["valid_until"] and row["known"]<=binding.get("known_at",binding["as_of"]))


def build(snapshot,binding,query,strategy,*,multiple_rate_values=False):
    if strategy not in ("full","lexical","reference"):
        raise ValueError("unsupported strategy")
    if (binding.get("allow") is not True or binding["destination"]!="SIM-local-model"
            or type(binding.get("epoch")) is not int or type(snapshot.get("epoch")) is not int
            or binding["epoch"]!=snapshot["epoch"]):
        raise PermissionError("current_source_policy")
    allowed=[r for r in snapshot["items"] if permitted(r,binding)]
    candidates=[r for r in allowed if r["kind"] in binding["required"]]
    counts=Counter(r["kind"] for r in candidates)
    if (not binding["required"] or set(counts)!=set(binding["required"])
            or any(n!=1 for kind,n in counts.items() if not (multiple_rate_values and kind=="value"))
            or any(not r["unit"] or not r["root"] or not r["text"] for r in candidates)):
        raise ValueError("missing_conflicting_or_unverified")
    selected=allowed if strategy=="full" else candidates
    if strategy=="lexical":
        tokens=set(re.findall(r"\w+",query.casefold()))
        selected=sorted(selected,key=lambda r:(-len(tokens.intersection(re.findall(r"\w+",r["text"].casefold()))),r["root"]))
    docs=[dict(root=r["root"],hash=pin(r),text=r["text"],unit=r["unit"],kind=r["kind"],
               scope=r["scope"],valid_from=r["valid_from"],valid_until=r["valid_until"]) for r in selected]
    if strategy=="reference":
        docs=[{"root":r["root"],"hash":r["hash"]} for r in docs]
    return {"strategy":strategy,"binding":dict(binding),"snapshot":pin(snapshot),"docs":docs}


def reopen(package,snapshot,live):
    if (live.get("allow") is not True or type(live.get("epoch")) is not int
            or type(package["binding"].get("epoch")) is not int or type(snapshot.get("epoch")) is not int
            or canonical(live)!=canonical(package["binding"]) or snapshot["epoch"]!=live["epoch"]
            or pin(snapshot)!=package["snapshot"]):
        raise PermissionError("live_source_or_caller_changed")
    rows={(r["root"],pin(r)):r for r in snapshot["items"] if permitted(r,live)}
    hydrated=[]
    for doc in package["docs"]:
        row=rows.get((doc["root"],doc["hash"]))
        if not row:
            raise PermissionError("unresolved_source_reference")
        hydrated.append(row)
    required=set(live["required"])
    if {r["kind"] for r in hydrated if r["kind"] in required}!=required:
        raise ValueError("missing_hard_atom")
    return hydrated
