"""Experimental adapter from a trusted, versioned fixture registry to the signed pure function."""
from graphlib import CycleError, TopologicalSorter


def evaluate(registry, locator, tenant, revision, profile, now, deadline, budget, discover):
    snapshot = registry.get(locator)
    if snapshot is None:
        return {"decision":"unknown_source", "rounds":0}
    def stop(reason, rounds=0):
        return {"decision":reason, "rounds":rounds}
    if snapshot["tenant"] != tenant or snapshot["profile"] != profile["profile_id"]:
        return stop("scope")
    if snapshot["active"] is not True:
        return stop("inactive")
    if snapshot["revision"] != revision:
        return stop("revision")
    if not snapshot["from"] <= now < snapshot["until"]:
        return stop("expired")
    atoms = {row["id"]:row for row in snapshot["atoms"]}
    if len(atoms) != len(snapshot["atoms"]) or set(atoms) != set(profile["baseline_required_ids"]):
        return stop("incomplete")
    if any(not atom["id"] or not atom["requires"] for atom in atoms.values()):
        return stop("empty_hard")
    canonical = {a["id"]:a for a in profile["obligations"]}
    for name, atom in atoms.items():
        if atom["requires"] != [name]:
            return stop("mapping_conflict")
        if atom["condition"] != canonical[name]["condition"]:
            return stop("condition")
        if not set(canonical[name]["dependencies"]).issubset(atom["depends"]):
            return stop("incomplete")
    for fact in snapshot["facts"]:
        if fact.get("verified") is not True or fact["status"] not in ("true","false","unknown"):
            return stop("fact_authority")
    graph = TopologicalSorter()
    required = []
    for name, atom in atoms.items():
        predicate = atom["condition"]
        if predicate["op"] == "const":
            active = predicate["value"]
        elif predicate["op"] == "eq" and predicate["path"] in snapshot["context"]:
            active = snapshot["context"][predicate["path"]] == predicate["value"]
        else:
            return stop("condition")
        if not isinstance(active,bool):
            return stop("condition")
        if active:
            required.extend(atom["requires"])
        if any(dep not in atoms for dep in atom["depends"]):
            return stop("incomplete")
        graph.add(name,*atom["depends"])
    try:
        graph.prepare()
    except CycleError:
        return stop("cycle")
    rounds = 0
    while graph.is_active():
        if rounds >= budget:
            return stop("budget",rounds)
        if now + rounds >= deadline or now + rounds >= snapshot["until"]:
            return stop("deadline",rounds)
        ready = graph.get_ready()
        graph.done(*ready)
        rounds += 1
    rules = [{"id":"bounded","action":"evaluate","jurisdiction":tenant,"requires":required}]
    result = discover("evaluate",tenant,rules,snapshot["facts"],[])
    return {"decision":result["disposition"],"rounds":rounds,"result":result}
