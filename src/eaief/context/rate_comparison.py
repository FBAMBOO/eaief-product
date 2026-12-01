"""Resolve a registered two-period group-rate table from the current authorized evidence."""
from decimal import Decimal
from fractions import Fraction
import json
import re

from eaief.reasoning import Insufficient, Reasoner


def validate_comparison(binding):
    if (not isinstance(binding,dict) or not {"heading","periods"}<=set(binding)<={"heading","periods","delivery"}
            or ("delivery" in binding and binding["delivery"]!="facts")):
        raise ValueError("A rate comparison requires a table heading and two periods")
    periods=binding["periods"]
    if (not isinstance(periods,list) or len(periods)!=2
            or not all(isinstance(x,str) and 0<len(x)<=160 and x.strip()==x
                       and not any(ord(ch)<32 for ch in x) for x in [binding["heading"],*periods])
            or periods[0]==periods[1]):
        raise ValueError("Invalid comparison heading or periods")


def _panel(rows,periods):
    if not isinstance(rows,list) or not rows:
        raise ValueError("missing rows")
    values={}
    for row in rows:
        if not isinstance(row,list) or len(row)!=5:
            raise ValueError("invalid row")
        period,group,*numbers=row
        if (period not in periods or not isinstance(group,str) or not group.strip() or (period,group) in values
                or any(type(n) not in (int,Decimal) or not Decimal(n).is_finite()
                       or abs(Decimal(n).adjusted())>100 for n in numbers)):
            raise ValueError("invalid group observation")
        units,hours,displayed=map(Fraction,numbers)
        if hours<=0 or abs(units/hours-displayed)>Fraction(1,10000):
            raise ValueError("inconsistent rate observation")
        values[period,group]=(units,hours)
    groups=[{g for p,g in values if p==period} for period in periods]
    if not groups[0] or groups[0]!=groups[1]:
        raise ValueError("unmatched group membership")
    return values


def resolve_comparison(binding,documents):
    periods=binding["periods"]
    marker=re.compile(r"^"+re.escape(binding["heading"])+r"[ \t]+",re.MULTILINE)
    decoder=json.JSONDecoder(parse_float=Decimal)
    agreed=None
    witnesses=[]
    try:
        for doc in documents:
            if doc["kind"]!="value":
                continue
            found=False
            for match in marker.finditer(doc["text"]):
                found=True
                body=doc["text"][match.end():]
                data,end=decoder.raw_decode(body)
                if body[end:].partition("\n")[0].strip():
                    raise ValueError("unrecognized table suffix")
                panel=_panel(data,periods)
                if agreed is not None and panel!=agreed:
                    raise ValueError("sources disagree")
                agreed=panel
                witnesses.append(dict(source=doc["source_ref"],evidence=doc["evidence_ref"],snapshot=doc["source_snapshot"]))
            if not found:
                return dict(status="unresolved",reason="registered source table unavailable")
    except (ValueError,TypeError,RecursionError,ArithmeticError):
        return dict(status="unresolved",reason="incomplete, inconsistent or conflicting source table")
    if not witnesses:
        return dict(status="unresolved",reason="registered source table unavailable")
    totals=[]
    for period in periods:
        pairs=[pair for (p,_),pair in agreed.items() if p==period]
        totals.append(sum(u for u,_ in pairs)/sum(h for _,h in pairs))
    rows=[(p,g,u,h,None) for (p,g),(u,h) in agreed.items()]
    try:
        terms=Reasoner._decompose(rows,dict(zip(("m1","m2"),periods)))
    except (Insufficient,ValueError,ArithmeticError):
        return dict(status="unresolved",reason="group rates cannot be compared")
    baseline,current=totals
    delta=current-baseline
    if Fraction(terms["delta"])!=delta:
        return dict(status="unresolved",reason="group components do not reconcile")
    return dict(status="verified",periods=periods,baseline=str(baseline),current=str(current),
                within=terms["rate"],mix=terms["mix"],delta=str(delta),
                relative_change=str(delta/baseline) if baseline else None,witnesses=witnesses)
