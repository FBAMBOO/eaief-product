"""Read-only analysis functions for registered efficiency results and versioned rule sources."""
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
import math


def productivity(rows, months):
    """Decompose a ratio of sums using current hours shares for the within-team effect and baseline team rates for the mix."""
    if len(months) != 2 or months[0] >= months[1]:
        raise ValueError("Two ordered calendar months are required")
    by_month = {m: {} for m in months}
    for month, team, units, hours, reported_rate in rows:
        if month not in by_month or not isinstance(team, str) or not team or team in by_month[month]:
            raise ValueError("Invalid or duplicated month and team")
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in (units, hours, reported_rate)):
            raise ValueError("Missing or nonnumeric measurement")
        if units < 0 or hours <= 0 or not math.isclose(reported_rate, units/hours, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("Invalid denominator, units or ratio")
        by_month[month][team] = Fraction(str(units)), Fraction(str(hours))
    first, second = [by_month[m] for m in months]
    if not first or first.keys() != second.keys():
        raise ValueError("A matched team panel is required")
    totals = [sum(h for _,h in group.values()) for group in (first,second)]
    rates = [sum(u for u,_ in group.values())/h for group,h in zip((first,second),totals)]
    within = mix = Fraction(0)
    for team in first:
        u0,h0 = first[team]
        u1,h1 = second[team]
        r0,r1 = u0/h0,u1/h1
        s0,s1 = h0/totals[0],h1/totals[1]
        within += s1*(r1-r0)
        mix += r0*(s1-s0)
    if within+mix != rates[1]-rates[0]:
        raise ValueError("Components do not reconcile to the native change")
    return dict(months=list(months),rates=list(map(float,rates)),within=float(within),mix=float(mix),
                difference=float(rates[1]-rates[0]),causal=False)


def answer_rules(reader, refs, scope, *, department, term, as_of):
    """Reopen all sources under the current reader, retain cited conflicts and return scoped statements."""
    when = date.fromisoformat(as_of)
    if not department or not term or not refs or len(set(refs)) != len(refs):
        raise ValueError("Supply a unique source set, a selected term and department")
    entries = []
    for key, version in refs:
        raw = reader.read(key, version, scope)
        body = json.loads(raw)
        if body["department"] != department or body["term"] != term:
            continue
        start,end = date.fromisoformat(body["valid_from"]),date.fromisoformat(body["valid_until"])
        if start >= end or body["kind"] not in {"rule","exception","decision"}:
            raise ValueError("Invalid source interval or document type")
        if not isinstance(body["statement"], str) or not body["statement"].strip():
            raise ValueError("Rule source is missing a statement")
        entries.append(dict(kind=body["kind"],statement=body["statement"],applies=start<=when<end,
                            citation=dict(key=key,revision=version,sha256=sha256(raw).hexdigest())))
    # Close the read using the current source authority after evaluating all documents.
    for row in entries:
        ref = row["citation"]
        if sha256(reader.read(ref["key"],ref["revision"],scope)).hexdigest()!=ref["sha256"]:
            raise PermissionError("Undergoing a source revision")
    current = [r for r in entries if r["kind"]=="rule" and r["applies"]]
    exceptions = [r for r in entries if r["kind"]=="exception" and r["applies"]]
    historic = [r for r in entries if not r["applies"] or r["kind"]=="decision"]
    distinct = {r["statement"] for r in current}
    if len(distinct) != 1:
        return dict(status="unresolved",current=current,exceptions=[],history=historic,
                    questions=["The selected term and department have no unique current rule."])
    return dict(status="cited",current=current,exceptions=exceptions,history=historic,
                questions=["Historical approval concerns its original scope only. Refer any new exception to the policy owner."] if historic else [])
