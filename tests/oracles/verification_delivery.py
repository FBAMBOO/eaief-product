"""Check delivered bytes independently against original part locations and stored assessments."""

import json


def parts_from_wire(wire):
    """Read the three closed envelope fields, preserving each array element's exact bytes."""

    def unique(pairs):
        assert len(dict(pairs)) == len(pairs)
        return dict(pairs)

    decoder = json.JSONDecoder(object_pairs_hook=unique)
    text = wire.decode()
    document = decoder.decode(text)
    assert set(document) == {"format", "version", "parts"}
    assert (
        document["format"] == "eaief.claim-answer"
        and type(document["version"]) is int
        and document["version"] == 1
    )
    assert isinstance(document["parts"], list) and document["parts"]

    def space(k):
        while k < len(text) and text[k] in " \n\t\r":
            k += 1
        return k

    position = space(0) + 1
    while True:
        name, end = decoder.raw_decode(text, space(position))
        colon = space(end)
        assert text[colon] == ":"
        position = space(colon + 1)
        if name == "parts":
            break
        _, end = decoder.raw_decode(text, position)
        position = space(end) + 1
    assert text[position] == "["
    elements = []
    for index, expected in enumerate(document["parts"]):
        start = space(position + 1)
        value, end = decoder.raw_decode(text, start)
        assert value == expected
        elements.append(
            (len(text[:start].encode()), len(text[:end].encode()), text[start:end].encode())
        )
        position = space(end)
        assert text[position] == ("," if index + 1 < len(document["parts"]) else "]")
    return elements


def verify_delivery(row, assessed):
    raw = row.raw_answer.encode()
    presence = {p.claim.id: p.present for p in row.claim_presence}
    assert len(presence) == len(assessed) == len(row.assessments)
    assert {a.id for _, a in assessed} == {ref.id for ref in row.assessments}
    assert set(presence) == {c.id for c, _ in assessed}
    if row.disposition in ("escalated", "withheld"):
        assert row.delivered_answer is None and not any(presence.values())
        return
    if row.disposition == "released":
        assert row.delivered_answer.encode() == raw
        assert all(a.outcome == "supported" for c, a in assessed if c.material)
        assert all(presence.values())
        return
    assert row.disposition == "qualified" and row.edits
    assert (row.marking_format.name, row.marking_format.version) == ("eaief.qualification", "1")
    number = 0
    while f"eaief.qualification/1#{number}#".encode() in raw:
        number += 1
    expected_mark = {
        "mark": {
            "format": "eaief.qualification",
            "token": f"eaief.qualification/1#{number}#",
            "version": "1",
        }
    }
    expected_bytes = json.dumps(expected_mark, sort_keys=True, separators=(",", ":")).encode()
    claims = {c.id: (c, a) for c, a in assessed}
    edits = {e.claim.id: e for e in row.edits}
    assert len(edits) == len(row.edits)
    assert set(edits) == {i for i, (_, a) in claims.items() if a.outcome != "supported"}
    output = row.delivered_answer.encode()
    old_pos = new_pos = 0
    for edit in row.edits:
        c, _ = claims[edit.claim.id]
        assert c.span == edit.raw_span and c.span.start >= old_pos and not presence[c.id]
        width = c.span.start - old_pos
        assert output[new_pos : new_pos + width] == raw[old_pos : c.span.start]
        new_pos += width
        assert edit.inserted_at == new_pos
        assert (
            edit.inserted.encode()
            == expected_bytes
            == output[new_pos : new_pos + len(expected_bytes)]
        )
        new_pos += len(expected_bytes)
        old_pos = c.span.end
    assert raw[old_pos:] == output[new_pos:]
    original_parts, delivered_parts = parts_from_wire(raw), parts_from_wire(output)
    removed = {(e.raw_span.start, e.raw_span.end) for e in row.edits}
    assert len(original_parts) == len(delivered_parts)
    for (start, end, before), (_, _, after) in zip(original_parts, delivered_parts, strict=True):
        assert after == (expected_bytes if (start, end) in removed else before)
    for i, (c, a) in claims.items():
        assert presence[i] == (a.outcome == "supported")
        if not presence[i]:
            assert (c.span.start, c.span.end, raw[c.span.start : c.span.end]) in original_parts
    assert any(c.material and presence[i] for i, (c, _) in claims.items())


def check_certificate(certificate, expected, procedure):
    """Verify the method, actual parameters, recorded operands, outcome and result address."""
    from eaief.model import ClaimAssessment

    data = certificate.replay_inputs.unpack()
    assert (
        certificate.method == procedure.method
        and data["parameters"] == procedure.parameters.unpack()
    )
    assert (
        certificate.procedure.id,
        certificate.procedure.revision,
        certificate.procedure.tenant,
    ) == (procedure.id, procedure.revision, procedure.tenant)
    assert (certificate.result.id, certificate.result.revision, certificate.result.tenant) == (
        expected.id,
        expected.revision,
        expected.tenant,
    )
    result = replay_certificate(certificate)
    if certificate.method.name == "eaief.delivery":
        assert result == expected.disposition
        failed = any(
            a["material"] and a["outcome"] != "supported" for a in data["inputs"]["assessments"]
        )
        assert expected.outcome == (
            "passed" if result == "released" else "failed" if failed else "unknown"
        )
    elif isinstance(expected, ClaimAssessment):
        assert result == expected.outcome
    else:
        assert expected.detail == result
        assert (
            expected.outcome
            == {
                "supported": "passed",
                "not_verifiable": "unknown",
                "unsupported": "failed",
                "contradicted": "failed",
            }[result]
        )
    return result


def replay_certificate(certificate):
    """Recompute the outcome using just the certificate, without storage or the service."""
    import hashlib
    from dataclasses import asdict
    from fractions import Fraction
    from math import prod

    from eaief.kernel.canonical import canonical_json

    env = certificate.replay_inputs.unpack()
    data, params = env["inputs"], env["parameters"]
    assert (
        certificate.parameters_digest
        == "sha256:" + hashlib.sha256(canonical_json(params)).hexdigest()
    )
    assert env["result"] == asdict(certificate.result)
    method = certificate.method.name
    if method == "eaief.delivery":
        outcomes = [x["outcome"] for x in data["assessments"] if x["material"]]
        obligations = set(data["decision"]["obligations"])
        if data["decision"]["effect"] == "deny":
            result = "withheld"
        elif obligations == {"escalate"}:
            result = "escalated"
        elif (
            not obligations
            and data["complete"]
            and data["package_available"]
            and not data["blank"]
            and all(v == "supported" for v in outcomes)
            and any(x["outcome"] == "supported" for x in data["assessments"])
        ):
            result = "released"
        elif (
            obligations == {"qualify"}
            and data["qualifiable"]
            and params["risk"] is not None
            and data["complete"]
            and data["package_available"]
            and not data["blank"]
        ):
            result = "qualified"
        else:
            result = "withheld"
        assert result == data["disposition"]
        return result
    claim = data["claim"]
    if method == "eaief.claim-assessment":
        votes = [v["outcome"] for v in data["votes"] if v["applies"]]
        proposition = claim["proposition"]
        kind = proposition["kind"]
        req = data["requirement"]

        def stated(value):
            if isinstance(value, dict):
                return any(stated(child) for child in value.values())
            if isinstance(value, list):
                return any(stated(child) for child in value)
            return value is not None and (not isinstance(value, str) or bool(value.strip()))

        flags = {}
        matches = []
        eligible = []
        for r in data["records"]:
            rec = r["record"]
            roles = r["roles"]
            same = (
                roles == claim["subjects"]
                if r["ordered"]
                else sorted(roles) == sorted(claim["subjects"])
            )
            same = same and rec["predicate"] == claim["predicate"]
            scope = req["evidence_rule"]["authority"] if req else None
            auth = bool(
                req
                and req.get("selector")
                and r["registered_scope"]
                and rec["authority"]["domain"] == scope["domain"]
                and rec["predicate"] in scope["predicates"]
                and set(roles) <= set(scope["subjects"])
                and (r["type"], r["type_revision"])
                == (req["selector"]["type_id"], req["selector"]["type_revision"])
            )
            valid = r["standing"] == ["final"] and rec["record_status"] == "final"
            captured = r["captured"] and stated(r["value"])
            flags[r["ref"]["id"]] = (same, auth, valid, captured)
            if same:
                matches.append(r)
                if auth and valid and captured:
                    eligible.append(r)
        chosen = (
            [r for r in data["records"] if r["ref"] in claim["citations"]]
            if claim["citations"]
            else (eligible or matches)
        )
        if not data["complete"] or not data["available"]:
            votes.append("not_verifiable")
        if kind != "opaque" and data["available"]:
            if claim["citations"] and len(chosen) != len(claim["citations"]):
                votes.append("unsupported")
            for r in chosen:
                if not all(flags[r["ref"]["id"]]):
                    votes.append("unsupported")
                for span in claim.get("source_spans", []):
                    if span["evidence"] != r["ref"]:
                        continue
                    pointer = span["pointer"]
                    if pointer != r["pointer"] and not (
                        kind in ("numeric", "entailment") and pointer.startswith(r["pointer"] + "/")
                    ):
                        votes.append("unsupported")
            if kind == "record":
                if any(
                    r["fits"] and canonical_json(r["value"]) != canonical_json(proposition["value"])
                    for r in eligible
                ):
                    votes.append("contradicted")
            elif len({canonical_json(r["value"]) for r in eligible}) > 1:
                votes.append("contradicted")
            if kind == "abstention":
                if eligible:
                    votes.append("contradicted")
                elif (
                    claim["citations"]
                    or not claim.get("cited_gap")
                    or not any(
                        g["gap"] == claim["cited_gap"]
                        and g["requirement"] == claim.get("requirement")
                        and g["gap"] in data["confirmed_gaps"]
                        and sorted(g["subjects"]) == sorted(claim["subjects"])
                        for g in data["package_gaps"]
                    )
                ):
                    votes.append("unsupported")
            elif "supported" in votes and not any(r in eligible for r in chosen):
                votes.append("unsupported")
        if not votes:
            votes.append("not_verifiable")
        result = next(
            (x for x in ("contradicted", "unsupported", "not_verifiable") if x in votes),
            "supported",
        )
    else:
        codes = {r["code"] for r in data["reasons"]}
        tr = data["trace"]
        prop = claim["proposition"]
        if codes & {"verifier_failure", "verifier_timeout"}:
            result = "not_verifiable"
        elif method == "structured-record":
            if prop["kind"] == "abstention":
                result = (
                    "contradicted"
                    if tr["values"]
                    else "supported"
                    if claim.get("cited_gap")
                    else "not_verifiable"
                )
            else:
                result = (
                    "unsupported"
                    if not tr["values"]
                    else "supported"
                    if all(canonical_json(v) == canonical_json(prop["value"]) for v in tr["values"])
                    else "contradicted"
                )
        elif method == "numeric-recomputation":
            if tr is None or "recomputed" not in tr:
                result = "unsupported" if "operand_unavailable" in codes else "not_verifiable"
            else:
                values = [Fraction(str(v)) for v in tr["operands"]]
                op = tr["operation"]
                assert op in tr["rule"]["operations"] and all(u == tr["unit"] for u in tr["units"])
                exact = {
                    "sum": lambda: sum(values),
                    "difference": lambda: values[0] - values[1],
                    "product": lambda: prod(values),
                    "quotient": lambda: values[0] / values[1],
                    "mean": lambda: sum(values) / len(values),
                }[op]()
                assert Fraction(tr["exact"]) == exact
                rounded = exact
                if tr["rule"]["rounding"] == "half_even":
                    scale = 10 ** tr["rule"]["places"]
                    rounded = Fraction(round(exact * scale), scale)
                assert Fraction(tr["recomputed"]) == rounded
                result = (
                    "supported"
                    if abs(Fraction(str(prop["value"])) - rounded)
                    <= Fraction(tr["rule"]["tolerance"])
                    else "contradicted"
                )
        elif method == "citation-entailment":
            if tr and tr.get("response") is not None:
                assert tr["observation"] in [
                    dict(kind=r.kind, id=r.id, revision=r.revision, tenant=r.tenant)
                    for r in certificate.premises
                ]
                try:
                    reply = json.loads(tr["response"])
                    result = (
                        {
                            "supports": "supported",
                            "does not support": "unsupported",
                            "cannot tell": "not_verifiable",
                        }.get(reply["verdict"], "not_verifiable")
                        if isinstance(reply, dict)
                        and set(reply) == {"verdict"}
                        and isinstance(reply["verdict"], str)
                        else "not_verifiable"
                    )
                except ValueError:
                    result = "not_verifiable"
            else:
                result = "unsupported" if "citation_unavailable" in codes else "not_verifiable"
        else:
            raise AssertionError("Unknown procedure for independent replay")
    assert result == data["outcome"]
    return result
