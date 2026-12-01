"""Local trust store. An authenticated SIM workload is injected by the test transport."""
from datetime import datetime
from hashlib import sha256
import json
from server import Deny, EVENTS, PRODUCERS, TYPES, checked, digest, ref_key, walk_refs

def instant(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))

class Registry:
    def __init__(self, records, readers, source_grants, artifacts, authorities):
        self.records, self.readers = records, readers
        self.source_grants, self.artifacts, self.authorities = source_grants, artifacts, authorities

    def resolve(self, ref, tenant, subject):
        key = ref_key(ref)
        if key[0] != tenant or subject not in self.readers.get(key, ()) or key not in self.records:
            raise Deny("REFERENCE_HIDDEN")
        record = self.records[key]
        # Payload rows must agree with their immutable storage key. Relation.kind etc. are
        # business discriminators; the resource type is selected by its storage namespace.
        for field, expected in (("tenant", key[0]), ("id", key[2]), ("revision", key[3])):
            if field in record and record[field] != expected:
                raise Deny("REFERENCE_IDENTITY")
        if record.get("resource_kind", key[1]) != key[1]:
            raise Deny("REFERENCE_KIND")
        if key[1] == "artifact" and record.get("kind","artifact") != "artifact":
            raise Deny("REFERENCE_KIND")
        typed = {"evidence":"Evidence","validation":"Validation","information":"InformationObject"}
        if key[1] in typed and "producer_ref" in record:
            checked(typed[key[1]],record)
            if record["producer_ref"] != tenant + ":" + PRODUCERS[typed[key[1]]]:
                raise Deny("REFERENCE_PRODUCER")
        if record.get("revoked", False):
            raise Deny("REVOKED")
        return record

    def admit(self, kind, record, workload, tenant, subject, at, origin=None):
        checked(kind, record)
        allowed = [tenant + ":" + mod for mod in PRODUCERS[kind].split("/")]
        if record["tenant"] != tenant or workload not in allowed or workload != record["producer_ref"]:
            raise Deny("UNTRUSTED_PRODUCER")
        for r in walk_refs(record):
            self.resolve(r, tenant, subject)
        if kind == "ReasoningCertificate":
            parameters = self.resolve(record["parameters_ref"],tenant,subject)
            if not parameters.get("digest") or parameters["digest"] != record["parameter_digest"]:
                raise Deny("CERTIFICATE_PARAMETERS")
            procedure = self.resolve(record["procedure_ref"],tenant,subject)
            if not procedure.get("digest"):
                raise Deny("CERTIFICATE_PROCEDURE")
        if kind == "Validation":
            if record["output_digest"] != digest(record["actual"]):
                raise Deny("VALIDATION_OUTPUT_DIGEST")
            # The registered oracle executes before this integrity boundary. A generic
            # validator cannot infer business success by comparing arbitrary JSON values.
            if record["status"] == "pass":
                oracle = self.resolve(record["oracle_ref"],tenant,subject)
                if not oracle.get("digest"):
                    raise Deny("VALIDATION_ORACLE_UNBOUND")
                target = self.resolve(record["subject_ref"],tenant,subject)
                if (record["subject_ref"]["kind"] == "information" and "content" in target
                        and record["input_digest"] != digest(target["content"])):
                    raise Deny("VALIDATION_INPUT_DIGEST")
        if kind == "Event":
            trusted = tenant + ":" + EVENTS[record["type"]]["logical_producer"]
            if origin != trusted or record["origin_producer_ref"] != origin:
                raise Deny("EVENT_ORIGIN")
        if kind == "Approval":
            b = record["binding"]
            if (b["tenant"] != tenant or b["task_id"] != record["task_id"] or b["requester_ref"] == record["approver_ref"]
                    or digest(b) != record["binding_digest"]):
                raise Deny("INVALID_APPROVAL_BINDING")
        if kind != "InformationObject":
            return
        t = record["temporal"]
        start, end = t["valid_from"], t["valid_until"]
        if start["kind"] == end["kind"] == "instant" and instant(start["value"]) >= instant(end["value"]):
            raise Deny("INVALID_VALID_INTERVAL")
        if t["recorded_until"] and instant(t["recorded_from"]) >= instant(t["recorded_until"]):
            raise Deny("INVALID_RECORDED_INTERVAL")
        if record["lifecycle_state"] == "active" and "unknown" in (start["kind"], end["kind"]):
            raise Deny("UNKNOWN_VALIDITY")
        entry = TYPES.get(record["type"])
        if not entry or entry["schema_version"] != record["type_version"]:
            raise Deny("UNREGISTERED_TYPE")
        src = record["source"]
        source = (tenant, subject, src["source_id"], src["version"], src["locator"])
        if source not in self.source_grants:
            raise Deny("NO_SOURCE_AUTHORITY")
        if "artifact_ref" in record:
            ar = record["artifact_ref"]
            stored = self.resolve(ar, tenant, subject)
            if any(stored.get(k) != ar[k] for k in ("digest","locator","media_type","access_policy_ref","valid_until")):
                raise Deny("ARTIFACT_BINDING")
            if ar["valid_until"] and at >= instant(ar["valid_until"]):
                raise Deny("ARTIFACT_EXPIRED")
            raw = self.artifacts.get(ref_key(ar))
            if raw is None or "sha256:" + sha256(raw).hexdigest() != ar["digest"]:
                raise Deny("ARTIFACT_DIGEST")
            from server import load_wire
            payload = load_wire(raw)
        else:
            payload = record["content"]
        checked(entry["payload_schema"].split("/")[-1], payload)
        if record["epistemic_status"] != "fact":
            return
        claim = (tenant,"information",record["id"],record["revision"])
        scope = digest(record["authority_scope"])
        if (source, scope) not in self.authorities:
            raise Deny("AUTHORITY_SCOPE")
        policy = self.authorities[(source, scope)]
        if not isinstance(policy, dict) or type(policy.get("min_direct_roots")) is not int or policy["min_direct_roots"] < 0:
            raise Deny("EVIDENCE_POLICY_UNKNOWN")
        roots = set()
        direct_roots = set()
        # Reverse index in production. The fixture scans its trusted decision ledger.
        for key, linked in self.records.items():
            if (key[:2] == (tenant, "evidence") and not linked.get("revoked")
                    and linked.get("polarity") == "opposes" and ref_key(linked["claim_ref"]) == claim):
                raise Deny("PENDING_COUNTEREVIDENCE")
        for r in record["evidence_refs"]:
            evidence = self.resolve(r, tenant, subject)
            checked("Evidence", evidence)
            esrc = evidence["source"]
            if ((tenant, subject, esrc["source_id"], esrc["version"], esrc["locator"]) not in self.source_grants
                    or evidence["producer_ref"] != tenant + ":M03" or ref_key(evidence["claim_ref"]) != claim
                    or evidence["polarity"] != "supports"):
                raise Deny("EVIDENCE_BINDING_OR_CONFLICT")
            for root in evidence["root_refs"]:
                stored = self.resolve(root, tenant, subject)
                material = self.artifacts.get(ref_key(root))
                if (material is None or "sha256:" + sha256(material).hexdigest() != evidence["digest"]
                        or stored.get("digest") != evidence["digest"] or not stored.get("root_family")):
                    raise Deny("ROOT_NOT_VERIFIED")
                roots.add(stored["root_family"])
                if evidence["directness"] in {"direct_observation","original_statement"}:
                    if stored.get("source_directness") != evidence["directness"]:
                        raise Deny("DIRECTNESS_UNVERIFIED")
                    direct_roots.add(stored["root_family"])
        if len(direct_roots)<policy["min_direct_roots"]:
            raise Deny("INSUFFICIENT_DIRECT_ROOTS")
        if not roots or sorted(roots) != sorted(record["trust_assessment"]["independence_groups"]):
            raise Deny("ROOT_FAMILY_MISMATCH")
        cited = {ref_key(e) for e in record["evidence_refs"]}
        checked_evidence = set()
        for ref in record["trust_assessment"]["validator_refs"]:
            validation = self.resolve(ref, tenant, subject)
            checked("Validation", validation)
            for r in walk_refs(validation):
                self.resolve(r,tenant,subject)
            if (validation["producer_ref"] != tenant + ":M09" or validation["status"] != "pass"
                    or ref_key(validation["subject_ref"]) != claim or validation["input_digest"] != digest(payload)
                    or validation["output_digest"] != digest(validation["actual"])
                    or validation["criterion"] != "fact-support:" + scope):
                raise Deny("VALIDATION_BINDING")
            checked_evidence.update(ref_key(e) for e in validation["evidence_refs"])
        if not cited <= checked_evidence:
            raise Deny("VALIDATION_EVIDENCE_MISMATCH")

def selectable(record, as_of, known_at):
    """Apply after admission, current authorization and revocation lookup."""
    t = record["temporal"]
    a,b=t["valid_from"],t["valid_until"]
    if record["lifecycle_state"] not in ("active","superseded") or "unknown" in (a["kind"],b["kind"]):
        return False
    return (instant(t["recorded_from"]) <= known_at
            and (not t["recorded_until"] or known_at < instant(t["recorded_until"]))
            and (a["kind"] != "instant" or instant(a["value"]) <= as_of)
            and (b["kind"] != "instant" or as_of < instant(b["value"])))

