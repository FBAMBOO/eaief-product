"""F1 isolated M04 port. All authorities passed to this port are internal test doubles."""
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from graphlib import CycleError, TopologicalSorter
import math
from pathlib import Path
import time
import rfc8785

DIMENSIONS = ("impact","irreversibility","sensitivity","uncertainty","scope","authority")
FLAGS = {"high_risk","medium_plus","critical_risk","state_change","needs_approval",
         "deploy_requested","deployed","publish_requested","staffing_decision","staffing_action",
         "learning_requested","reuse_observed"}
CLOSURES = ("information","evidence","reasoning","execution","result")
PINS=json.loads(Path(__file__).with_name("profile_pins.json").read_text("utf8"))


def truth(expr, values, allowed, max_depth=16, max_nodes=256, timeout=0.1):
    """Strong Kleene on a finite, typed allowlist. Any malformed/oversized expression is unknown."""
    end = time.monotonic() + timeout
    nodes = 0
    def scalar(v):
        if isinstance(v, str):
            return len(v) <= 1024
        return v is None or type(v) in (bool,int) or type(v) is float and math.isfinite(v)
    def eq(a, b):
        if a is None or b is None:
            return None
        if type(a) != type(b) and not (type(a) in (int,float) and type(b) in (int,float)):
            return False
        return a == b
    def rec(x, depth):
        nonlocal nodes
        nodes += 1
        if nodes > max_nodes or depth > max_depth or time.monotonic() >= end:
            raise ValueError("limit")
        op = x["op"]
        fields = {"const":{"value"}, "not":{"arg"}, "and":{"args"}, "or":{"args"},
                  "eq":{"path","value"}, "gt":{"path","value"}, "in":{"path","values"}, "exists":{"path"}}
        if set(x) != {"op"} | fields[op]:
            raise ValueError("fields")
        if op == "const":
            if x["value"] is None or type(x["value"]) is bool:
                return x["value"]
            raise ValueError("type")
        if op == "not":
            a = rec(x["arg"], depth+1)
            return None if a is None else not a
        if op in ("and","or"):
            if not isinstance(x["args"],list) or not 1 <= len(x["args"]) <= max_nodes:
                raise ValueError("args")
            terms = [rec(arg,depth+1) for arg in x["args"]]
            if op == "and":
                return False if False in terms else None if None in terms else True
            return True if True in terms else None if None in terms else False
        path = x["path"]
        if path not in allowed or path not in values:
            return None
        a = values[path]
        if not scalar(a):
            return None
        if op == "exists":
            return True
        if op == "in":
            vals = x["values"]
            if not isinstance(vals,list) or not 1 <= len(vals) <= 256 or not all(map(scalar,vals)):
                raise ValueError("in")
            matches = [eq(a,b) for b in vals]
            return True if True in matches else None if None in matches else False
        b = x["value"]
        if not scalar(b):
            return None
        if op == "eq":
            return eq(a,b)
        return a>b if type(a) in (int,float) and type(b) in (int,float) else None
    try:
        return rec(expr,0)
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def risk_band(vector):
    values = [vector.get(key) for key in DIMENSIONS]
    if any(type(v) is not int or v not in range(4) for v in values):
        return 3, True
    return max(values), False


@dataclass(frozen=True)
class Binding:
    tenant: str = "SIM-A"
    task: str = "task-a"
    revision: int = 1
    stage: str = "G2"
    subject: str = "analyst-A"
    scope: str = "team-A/description"
    purpose: str = "analysis"
    epoch: str = "policy-1"
    snapshot: str = "snapshot-1"


def select(registry, caps, stage):
    """Called by service on the authenticated TaskSpec, before any proposal is examined."""
    if not caps or any(c not in {f"CAP-{i:02}" for i in range(1,7)} for c in caps):
        raise ValueError("missing_capability")
    compiled = {}
    for cap in sorted(set(caps)):
        profile = registry.get((cap,stage))
        if not profile or profile["capability"] != cap or profile["stage"] != stage:
            raise ValueError("missing_profile")
        hashed=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
        if PINS.get(profile["profile_id"])!=hashed:
            raise ValueError("template_pin_mismatch")
        rows = profile["obligations"]
        ids = [o["id"] for o in rows]
        if not rows or len(ids)!=len(set(ids)) or set(ids)!=set(profile["baseline_required_ids"]):
            raise ValueError("invalid_profile")
        for row in rows:
            rid = row["id"]
            if row["stage"]!=stage or row["level"]!="hard" or (rid in compiled and compiled[rid]!=row):
                raise ValueError("profile_conflict")
            compiled[rid] = row
    return compiled


def evidence_result(rule, entries, binding, now):
    roots, polarities, refs, rejected = set(), set(), [], []
    for entry in entries:
        if entry["binding"] != asdict(binding) or entry["permit"] != "permit":
            rejected.append("denied")
        elif entry["source_class"] != rule["source_constraints"]["allow_source_class"] or entry["field"] != rule["source_constraints"]["field"]:
            rejected.append("invalid")
        elif entry["validator"] != rule["validator"] or entry["author"] == entry["validator"] or entry["authority"]!=rule["evidence_rule"]["authority_rule_ref"]:
            rejected.append("invalid")
        elif entry["observed"] > now or now-entry["observed"] > rule["freshness"]["max_age_seconds"] or now>=entry["expires"]:
            rejected.append("stale")
        elif entry["outcome"] != "pass" or not entry["root"] or not entry["id"]:
            rejected.append("insufficient_evidence")
        elif entry["conflict"] or entry["polarity"]=="opposes" and "opposes" not in rule["evidence_rule"]["required_polarities"]:
            return "conflict", []
        else:
            roots.add(entry["root"])
            polarities.add(entry["polarity"])
            refs.append(entry["id"])
    e = rule["evidence_rule"]
    if refs and len(roots)>=e["min_independent_roots"] and set(e["required_polarities"])<=polarities:
        return "satisfied", refs
    return (rejected[0] if rejected else "insufficient_evidence"), []


def digest(obj):
    return "sha256:"+hashlib.sha256(rfc8785.dumps(obj)).hexdigest()


def approval_matches(binding, vector, expected, issued, now):
    """Both records are resolved by service ports, separately from the proposed plan."""
    if not isinstance(expected,dict) or not isinstance(issued,dict):
        return False
    names = {"tenant","task_id","task_revision","requester_ref","plan_ref","plan_digest",
             "capability_ref","target_ref","environment","scope","parameters_digest",
             "expected_state_version","policy_epoch","idempotency_key","risk_vector","expires_at",
             "expected_effect_digest","preconditions_digest"}
    try:
        if not isinstance(expected.get("expires_at"),str) or not isinstance(issued.get("decided_at"),str):
            return False
        expires = datetime.fromisoformat(expected["expires_at"].replace("Z","+00:00"))
        issued_time = datetime.fromisoformat(issued["decided_at"].replace("Z","+00:00"))
        return (set(expected)==names and expires.tzinfo is not None and now<expires.timestamp()
                and issued_time.tzinfo is not None and issued_time.timestamp()<=now
                and issued["tenant"]==binding.tenant and issued["task_id"]==binding.task
                and issued["decision"]=="approved" and issued["producer_ref"]==binding.tenant+":M10"
                and issued["approver_ref"]!=binding.subject and bool(issued["attestation_ref"])
                and expected["tenant"]==binding.tenant and expected["task_id"]==binding.task
                and expected["task_revision"]==binding.revision and expected["requester_ref"]==binding.subject
                and expected["policy_epoch"]==binding.epoch and expected["risk_vector"]==vector
                and expected["scope"]["purpose"]==binding.purpose and expected["scope"]["resource_ids"]==[binding.scope]
                and expected==issued["binding"] and digest(expected)==issued["binding_digest"])
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


def evaluate(registry, caps, binding, evidence, policy, vector, facts, *, proposal=None,
             dynamic=(), waivers=(), now=100, na_grant=None):
    """An internal decision trace. The caller never supplies the trusted floor or a waiver-ID list."""
    def end(decision, reason, results=None, gaps=None):
        return dict(decision=decision,reason=reason,binding=asdict(binding),
                    results=results or {},gaps=gaps or [],closures=dict.fromkeys(CLOSURES,"not_evaluated"))
    try:
        floor = select(registry,caps,binding.stage)
    except ValueError as error:
        return end("NotEvaluated",str(error))
    if policy != "permit":
        return end("Blocked","policy_not_permit")
    if binding.stage=="G7" and facts.get("learning_requested") is not True:
        if (facts.get("learning_requested") is False and "CAP-06" not in caps and na_grant
                and na_grant.get("binding")==asdict(binding) and na_grant.get("issuer")=="M10"
                and na_grant.get("reason") and now < na_grant.get("expires",0)):
            return end("NotApplicable","authorized_no_learning")
        return end("Blocked","learning_applicability_unresolved")
    required = floor.copy()
    for item in dynamic:  # resolved by trusted asset/tool/risk/policy discovery, outside the agent payload
        rid = item["id"]
        prior=required.get(rid)
        levels={"optional":0,"soft":1,"hard":2}
        if (item["stage"]!=binding.stage or item["level"] not in levels or
                prior and (prior | {"level":item["level"]} != item or levels[item["level"]]<levels[prior["level"]])):
            return end("Blocked","dynamic_conflict")
        required[rid]=item
    actual = list(required.values()) if proposal is None else proposal
    rows = {o["id"]:o for o in actual}
    if len(actual)!=len(rows) or set(required)!=set(rows) or any(required[k]!=rows[k] for k in required):
        return end("Blocked","baseline_or_dynamic_definition_changed")
    try:
        deps = {k:set(o["dependencies"]).union(*o["alternatives"]) for k,o in rows.items()}
        if any(d-set(rows) for d in deps.values()) or any(not group for o in rows.values() for group in o["alternatives"]):
            return end("Blocked","unresolved_dependency")
        order = list(TopologicalSorter(deps).static_order())
    except CycleError:
        return end("Blocked","dependency_cycle")
    band,unknown = risk_band(vector)
    values = facts | dict(high_risk=band>=2,medium_plus=band>=1,critical_risk=band==3)
    if binding.stage=="G4" and "CAP-05" in caps and facts.get("state_change") is not True:
        return end("Blocked","business_action_effect_mismatch")
    if binding.stage=="G4" and unknown and facts.get("state_change") is not False:
        return end("Blocked","unresolved_effect_risk")
    # Policy controls approval applicability. Known high/critical state change always requires it.
    if band>=2 and facts.get("state_change") is True:
        values["needs_approval"]=True
    if binding.stage=="G4" and values.get("needs_approval") is True:
        if not approval_matches(binding,vector,facts.get("current_binding"),facts.get("issued_approval"),now):
            return end("Blocked","approval_binding_mismatch")
    results, gaps = {}, []
    hard, soft, applicable = [], [], 0
    for rid in order:
        rule = rows[rid]
        test = truth(rule["condition"],values,FLAGS)
        refs = []
        if test is False:
            state = "not_applicable"
        elif test is None:
            state = "unknown"
        elif any(results[d]["status"]!="satisfied" for d in rule["dependencies"]):
            state = "insufficient_evidence"
        elif any(not any(results[d]["status"]=="satisfied" for d in group) for group in rule["alternatives"]):
            state = "insufficient_evidence"
        else:
            state,refs = evidence_result(rule,evidence.get(rid,[]),binding,now)
        if test is not False and rule["level"]=="hard":
            applicable += 1
        results[rid] = dict(status=state,evidence=refs,level=rule["level"],
                            applicable="true" if test is True else "false" if test is False else "unknown")
        if state in {"satisfied","not_applicable"}:
            continue
        gaps.append(dict(requirement=rid,reason=state,owner=rule["owner"],impact=rule["acceptance"],
                         resolution=rule["failure_strategy"],risk=band))
        if rule["level"]=="hard":
            hard.append(rid)
        if rule["level"]=="soft":
            soft.append(rid)
    def waiver_for(rid):
        rule_ref = rows[rid]["soft_waiver_rule_ref"]
        return next((w["id"] for w in waivers if rule_ref is not None and w.get("id") and w["requirement"]==rid and w["rule"]==rule_ref and
                w["binding"]==asdict(binding) and w["issuer"]=="M10" and now < w["expires"]
                and w["reversible"] is True and w["owner"] and w["assumption"]),None)
    waiver_ids={rid:waiver_for(rid) for rid in soft}
    if hard or any(not value for value in waiver_ids.values()):
        report = end("Blocked","unresolved_requirement",results,gaps)
    elif not applicable:
        report = end("NotEvaluated","no_applicable_hard_floor",results,gaps)
    else:
        report = end("Conditional" if soft else "Ready","limited_to_exact_stage_scope",results,gaps)
    if report["decision"]=="Conditional":
        for rid, waiver_id in waiver_ids.items():
            results[rid]["waiver"]=waiver_id
    for closure in CLOSURES:
        relevant = [results[rid]["status"] for rid in rows if rows[rid]["source_constraints"]["closure"]==closure and rows[rid]["level"]=="hard"]
        if relevant:
            report["closures"][closure] = ("not_applicable" if all(s=="not_applicable" for s in relevant)
                    else "pass" if all(s in {"satisfied","not_applicable"} for s in relevant) else "fail")
    return report
