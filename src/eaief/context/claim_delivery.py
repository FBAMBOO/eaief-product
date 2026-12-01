"""Check a proposed choice against current, source-bound findings before returning it."""
from hashlib import sha256
import json
import re
import csv
from .claim_records import RecordFormat, endpoints, field


TOKEN = re.compile(r"[\w]+(?:[-./#][\w]+)*")
FINAL = {"final", "accepted", "approved", "verified", "adjudicated"}
WITHDRAWN = {"withdrawn", "revoked", "superseded", "retracted"}
DRAFT = {"draft", "provisional", "proposed", "working", "pending", "tentative", "unconfirmed"}
WORD = r"[\w-]+"
QUOTED = r"""['"]([^'"‘’\n]+)['"]"""


def _strings(values):
    return isinstance(values, list) and bool(values) and all(isinstance(v, str) and v.strip() for v in values)


def _validate(rule, options):
    if not isinstance(rule, dict) or set(rule) != {"pending_option", "claims"}:
        return False
    pending, claims = rule["pending_option"], rule["claims"]
    if pending is not None and pending not in options or not isinstance(claims, list) or not 1 <= len(claims) <= 32:
        return False
    for claim in claims:
        if not isinstance(claim, dict) or set(claim)-{"source_format"} != {
            "subjects","ordered","record_label","endpoint_fields","finding_field","outcomes","source_roots"
        }:
            return False
        subjects, fields, roots = (claim[k] for k in ("subjects","endpoint_fields","source_roots"))
        if (not _strings(subjects) or len(subjects) != 2 or subjects[0] == subjects[1]
                or not _strings(fields) or len(fields) not in (1,2) or len(set(fields)) != len(fields)
                or not _strings(roots) or len(roots) != len(set(roots))
                or not _strings([claim["record_label"], claim["finding_field"]]) or type(claim["ordered"]) is not bool):
            return False
        outcomes = claim["outcomes"]
        if (not isinstance(outcomes, dict) or not outcomes or any(k not in options or k == pending for k in outcomes)
                or not _strings(list(outcomes.values())) or len(set(outcomes.values())) != len(outcomes)):
            return False
        if "source_format" in claim:
            try:
                RecordFormat(claim)
            except (ValueError,TypeError):
                return False
    return True


def _text_rule(question, options, docs):
    code = TOKEN.pattern
    pairs = re.findall(r"\b(?i:compare)\s+("+code+r")\s+(?i:with|to|and)\s+("+code+r")",question)
    mentioned = {s for s in TOKEN.findall(question) if any(c.isdigit() for c in s)}
    identity = re.search(r"\b(identity|identical|(?:same|distinct|different) (?:entit(?:y|ies)|objects?|records?))\b",question,re.I)
    formal = re.search(r"\b(final|verified|accepted|approved|authoritative|adjudicated)\b",question,re.I)
    relational = re.search(r"\b(compare|comparison|relationship|pair|subjects?|endpoints?)\b",question,re.I)
    bare = re.fullmatch(r"\s*(?i:compare)\s+"+code+r"\s+(?i:with|to|and)\s+"+code+r"[?.]?\s*",question)
    comparison_question = len(mentioned)>=2 and re.search(r"\b(?:the same|different|equivalent)\s*\?",question,re.I)

    if not (identity or (formal and relational) or (bare and mentioned) or comparison_question):
        return None, False
    # Accept a narrow public instruction grammar. Unrecognized pair claims stay unresolved.
    if len(pairs)!=1 or pairs[0][0]==pairs[0][1] or mentioned-set(pairs[0]):
        return None, True
    subjects=list(pairs[0])
    label = re.search(r"\bonly (?:a|an|the) ([\w -]{2,80}?) for (?:precisely|exactly|both|these|those)\b", question, re.I)
    conditions = re.findall(r"\bif (?:the ("+WORD+r")|it) is "+QUOTED+r",\s*(?:use|return|choose|select) "+QUOTED, question, re.I)
    absent = re.findall(r"\bif the (?:required )?("+WORD+r") is (?:unavailable|absent|missing),\s*(?:use|return|choose|select) "+QUOTED, question, re.I)
    roles = re.findall(r"\bthe ("+WORD+r") (?:may|can) be (?:listed|recorded|reported) in either order\b",question,re.I)
    if (not label or not FINAL.intersection(label[1].casefold().split()) or len(conditions) != 2 or len(absent) != 1
            or len(roles)!=1):
        return None, True
    field = conditions[0][0]
    if not field or absent[0][0].casefold() != field.casefold() or conditions[1][0] not in ("",field):
        return None, True
    outcomes = {option:value for _,value,option in conditions}
    pending = absent[0][1]
    if len(outcomes) != 2 or len(set(outcomes.values())) != 2 or set(outcomes) | {pending} != set(options):
        return None, True
    claim = dict(subjects=subjects, ordered=False, record_label=label[1], endpoint_fields=roles,
                 finding_field=field, outcomes=outcomes, source_roots=list(dict.fromkeys(d["root"] for d in docs)))
    return {"pending_option":pending, "claims":[claim]}, True


def _unique(pairs):
    data = {}
    for k, v in pairs:
        if k in data:
            raise ValueError("Duplicate record field")
        data[k] = v
    return data


def _pair(row, fields):
    if any(isinstance(v,dict) for v in row.values()):
        return None
    if len(fields) == 1:
        values = row.get(fields[0])
    else:
        values = [row.get(k) for k in fields]
    return values if _strings(values) and len(values) == 2 and values[0] != values[1] else None


def _state(row, label, as_of, known_at, *, final_class=False):
    for key, timepoint in (("known_at",known_at),("known_from",known_at),("known_until",known_at),("valid_from",as_of),("valid_until",as_of)):
        if key in row:
            if type(row[key]) is not int or type(timepoint) is not int:
                return "ambiguous"
            if (timepoint >= row[key] if key in ("valid_until","known_until") else timepoint < row[key]):
                return "out_of_period"
    if any(k in row and type(row[k]) is not bool for k in WITHDRAWN):
        return "ambiguous"
    words=set(re.findall(r"\w+",label.casefold()))
    if words.intersection({"draft","provisional","proposed","working","suggestion","unverified","unapproved",
                           "not","no","non","never","unconfirmed","pending","awaiting","tentative","rejected","denied"}):
        return "not_final"
    if not final_class and "status" not in row and not words.intersection(FINAL):
        return "not_final"
    status = row.get("status", "final")
    if not isinstance(status, str):
        return "ambiguous"
    status = status.casefold()
    if any(row.get(k) for k in WITHDRAWN) or status in WITHDRAWN:
        return "withdrawn"
    if status in FINAL:
        return "final"
    return "not_final" if status in DRAFT else "ambiguous"


def _bound(document):
    source, evidence = document.get("source_ref"), document.get("evidence_ref")
    return (document.get("approved") is True and isinstance(source,dict) and isinstance(evidence,dict)
            and source.get("kind")=="information" and evidence.get("kind")=="evidence" and source.get("id")
            and type(source.get("revision")) is int and source["revision"] > 0 and evidence.get("revision")==source["revision"]
            and document.get("tenant") and document["tenant"]==source.get("tenant")==evidence.get("tenant")
            and isinstance(document.get("source_sha256"),str) and re.fullmatch("[a-f0-9]{64}",document["source_sha256"])
            and evidence.get("id")==document["source_sha256"] and isinstance(document.get("source_snapshot"),str)
            and re.fullmatch("[a-f0-9]{64}", document["source_snapshot"]))


def _inspect(claim, documents, as_of, known_at):
    roots = set(claim["source_roots"])
    selected = [d for d in documents if d["root"] in roots]
    rows, values, issues = [], set(), set()
    if {d["root"] for d in selected} != roots or any(not _bound(d) for d in selected):
        return dict(state="unbound_source", witnesses=[])
    label = re.compile(r"^\s*"+re.escape(claim["record_label"])+r"(?:\s*:\s*|\s+)(.*)$", re.I)
    other_row = re.compile(r"^\s*([\w -]{1,80}?)(?:\s*:\s*|\s+)(\{.*)$")
    terminal_markers=WITHDRAWN | {"withdrawal","revocation","retraction"}
    category_words=set(re.findall(r"\w+",claim["record_label"].casefold()))-FINAL
    schema=RecordFormat(claim) if "source_format" in claim else None
    for doc in selected:
        for number, text in enumerate(doc["text"].splitlines(), 1):
            match = label.fullmatch(text)
            lifecycle=False
            if schema is not None:
                try:
                    parsed=schema.read(text)
                    if parsed is None or parsed[0]=="draft":
                        continue
                    category,row=parsed
                    lifecycle=category=="withdrawn"
                    pair=endpoints(row,claim["endpoint_fields"])
                except (ValueError,KeyError,IndexError,RecursionError,csv.Error):
                    issues.add("ambiguous")
                    continue
            else:
                if match:
                    body=match[1]
                else:
                    other=other_row.fullmatch(text)
                    if not other:
                        continue
                    words=set(other[1].casefold().split())
                    if not terminal_markers.intersection(words) or not category_words.issubset(words):
                        continue
                    lifecycle=True
                    body=other[2]
                try:
                    row = json.loads(body, object_pairs_hook=_unique)
                except (ValueError, RecursionError):
                    issues.add("ambiguous")
                    continue
                pair = _pair(row,claim["endpoint_fields"]) if isinstance(row,dict) else None
            if not _strings(pair) or len(pair)!=2 or pair[0]==pair[1]:
                issues.add("ambiguous")
                continue
            same = pair == claim["subjects"] if claim["ordered"] else set(pair)==set(claim["subjects"])
            if not same:
                continue
            state = _state(row,claim["record_label"],as_of,known_at,final_class=schema is not None)
            if lifecycle:
                if state!="out_of_period":
                    issues.add("withdrawn")
                continue
            if state in ("withdrawn","ambiguous"):
                issues.add(state)
            if state != "final":
                continue
            try:
                finding=field(row,claim["finding_field"]) if schema else row.get(claim["finding_field"])
            except (ValueError,KeyError,IndexError):
                issues.add("unrecognized_finding")
                continue
            if not isinstance(finding,str) or finding not in claim["outcomes"].values():
                issues.add("unrecognized_finding")
                continue
            values.add(finding)
            rows.append(dict(source=doc["source_ref"], evidence=doc["evidence_ref"], snapshot=doc["source_snapshot"],
                root=doc["root"], line=number, line_sha256=sha256(text.encode()).hexdigest(), subjects=pair, finding=finding))
    if len(values) > 1:
        issues.add("conflict")
    if issues:
        return dict(state=",".join(sorted(issues)), witnesses=rows)
    if not rows:
        return dict(state="no_final_finding", witnesses=[])
    value, = values
    return dict(state="supported", option=next(k for k,v in claim["outcomes"].items() if v==value), witnesses=rows)


def assess_choice(question, options, documents, raw_choice, *, rule=None, as_of=None, known_at=None, required=False):
    """Validate the generated choice. A different supported choice is never substituted for it."""
    if rule is None and not required:
        rule, relevant = _text_rule(question,options,documents)
        if not relevant:
            return dict(status="not_applicable",option=None,reason="no_pair_claim",witnesses=[],claims=[])
    elif rule is not None and not _validate(rule,options):
        rule = None
    if rule is None:
        return dict(status="pending_verification",option=None,reason="missing_rule",witnesses=[],claims=[])
    results = [_inspect(c,documents,as_of,known_at) for c in rule["claims"]]
    complete = all(c["state"]=="supported" for c in results)
    selection = options["ABC".index(raw_choice)] if isinstance(raw_choice,str) and raw_choice in ("A","B","C") else None
    supported = complete and all(c["option"]==selection for c in results)
    for claim in results:
        claim.pop("option",None)
        for witness in claim["witnesses"]:
            witness.pop("finding")
    witnesses = [w for item in results for w in item["witnesses"]]
    if supported:
        return dict(status="verified",option=selection,reason="all_claims_supported",witnesses=witnesses,claims=results)
    if not complete:
        return dict(status="pending_verification",option=rule["pending_option"],reason="insufficient_evidence",witnesses=witnesses,claims=results)
    return dict(status="pending_verification",option=None,reason="unsupported_choice",witnesses=witnesses,claims=results)
