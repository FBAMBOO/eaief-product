"""Explain contradictory evidence without modifying the signed rule engine's disposition."""
from collections import defaultdict

from obligations import discover_rounds as signed_rounds


def diagnose(result, rules, facts, catalog):
    required = set(result["required"])
    vocabulary = {predicate for rule in rules for predicate in rule["requires"]}
    aliases = defaultdict(set)
    for entry in catalog:
        if entry.get("signed") is True:
            aliases[entry["alias"]].add(entry["canonical"])
    by_predicate = defaultdict(lambda: {"true": set(), "false": set()})
    accepted_ids = set(result["supporting_fact_ids"])
    for fact in facts:
        predicate = fact["predicate"]
        if predicate not in vocabulary:
            targets = aliases.get(predicate, set())
            if len(targets) != 1:
                continue
            predicate = next(iter(targets))
        polarity = fact["status"]
        if predicate in required and fact["id"] in accepted_ids and polarity in {"true", "false"}:
            # Only the normalized evidence adapter owns source_root. A fact ID alone
            # locates a record but does not certify its root or independence.
            by_predicate[predicate][polarity].add((fact["id"], fact.get("source_root") or ""))
    conflicts = []
    for predicate, polarities in sorted(by_predicate.items()):
        if not all(polarities.values()):
            continue
        receipts = {side: [{"fact_id": fact_id, "source_root": root or None}
                           for fact_id, root in sorted(observations)]
                    for side, observations in polarities.items()}
        roots = {side: {root for _, root in observations if root}
                 for side, observations in polarities.items()}
        distinct = any(left != right for left in roots["true"] for right in roots["false"])
        conflicts.append({"predicate": predicate, "evidence": receipts,
                          "distinct_declared_roots": distinct})
    classification = "conflict" if conflicts and result["disposition"] == "insufficient" else result["disposition"]
    return {"classification": classification, "conflicts": conflicts}


def discover_rounds(discover, action, jurisdiction, first_rules, supplemental_rules, facts, catalog):
    result = signed_rounds(discover, action, jurisdiction, first_rules, supplemental_rules, facts, catalog)
    result["diagnostics"] = {
        "first": diagnose(result["first"], first_rules, facts, catalog),
        "final": diagnose(result["final"], [*first_rules, *supplemental_rules], facts, catalog),
    }
    return result
