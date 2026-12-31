"""Synthetic wire input strategies shared by domain contract tests."""

from datetime import UTC, datetime, timedelta
from functools import cache
from hashlib import sha256
from uuid import UUID

from hypothesis import strategies as st

from eaief.kernel.canonical import digest
from eaief.model import (
    CONTRACT_MODELS,
    MACHINES,
    AdapterManifest,
    Conflict,
    Delivery,
    Event,
    Evidence,
    KnowledgeTransition,
    ModelInputRecord,
    ModelObservation,
    Relation,
    Requirement,
    RetrievalPlan,
    RetrievalResult,
    Tombstone,
)

MODELS = {model.__name__: model for model in CONTRACT_MODELS}
WORDS = st.sampled_from(("sample", "open review", "first observation", "the café", 'quote "here"'))
INSTANT = datetime(2025, 1, 1, tzinfo=UTC)
CATALOGUE_EXTENSIONS = {
    Conflict: ("prevailing", "decision_validity"),
    Evidence: ("predecessor",),
    Relation: ("validity",),
}

# Full-shape examples are independent of the production serialization predicates.
RETRIEVAL_EXTENSIONS = {
    AdapterManifest: ("dimension",),
    RetrievalPlan: (
        "as_of",
        "history",
        "limit",
        "per_source_limit",
        "expansion_depth",
        "verification_limit",
        "deadline_seconds",
        "catalogue_query",
    ),
    RetrievalResult: (
        "object_ref",
        "locator",
        "method",
        "method_scores",
        "standing",
        "notice_position",
        "returned",
        "shortfall",
        "method_details",
    ),
}


BUDGET_EXTENSIONS = {
    "Budget": ("level", "stage", "exact_limit", "unlimited"),
    "Reservation": (
        "budgets",
        "task",
        "stage",
        "dimension",
        "unit",
        "exact_amount",
        "observed",
        "basis",
        "late",
        "overrun",
    ),
    "TaskSpecification": ("ambiguities", "fields"),
    "Requirement": ("selector",),
    "SufficiencyReport": ("stage", "assessments", "awaited_input"),
}
CONTEXT_EXTENSIONS = {
    "ProjectContext": ("budget",),
    "ModelInputRecord": ("render_format", "input_parts", "reproduction"),
    "ContextPackage": (
        "stage",
        "destination",
        "model_name",
        "purpose",
        "egress_resource",
        "sufficiency_report",
        "predecessor",
        "content_digest",
        "policy_revision",
        "specification",
        "specification_origin",
        "conditions",
        "open_gaps",
        "conflicts",
        "omissions",
        "render_format",
        "strategies",
        "budget",
        "tokenizer",
        "as_of",
        "known_at",
        "pins_required",
        "pins_retained",
        "relevant_tokens",
        "cached_tokens",
        "output_schema",
    ),
}
VERIFICATION_EXTENSIONS = {
    "Claim": ("observation", "span", "proposition", "source_spans", "cited_gap", "requirement"),
    "ClaimAssessment": ("check_reasons", "verifiers", "as_of", "known_at", "gap_witness"),
    "ReasoningCertificate": ("method", "replay_inputs"),
    "Validation": ("assessments", "certificates", "disposition"),
    "Delivery": (
        "observation",
        "input_record",
        "context",
        "validation",
        "decision",
        "classification",
        "previous",
        "edits",
        "marking_format",
        "gaps",
        "check_reasons",
        "claim_presence",
    ),
}
KNOWLEDGE_EXTENSIONS = {
    "KnowledgeItem": (
        "series",
        "scope",
        "knowledge_class",
        "valid_from",
        "valid_until",
        "content_digest",
    ),
    "Hold": ("released_at", "released_by", "release_reason"),
    "KnowledgeSelection": ("profile", "context", "previous"),
    "RequirementProfile": ("knowledge",),
    "InvalidationNotice": ("effects",),
    "ContextItem": ("knowledge",),
    "SubmitFeedback": ("category",),
    "PublishKnowledge": ("replaces",),
    "ProposeKnowledge": (
        "series",
        "scope",
        "knowledge_class",
        "valid_from",
        "valid_until",
        "dependencies",
    ),
}
WORKFLOW_EXTENSIONS = {
    "Task": (
        "run",
        "effective_mode",
        "mode_decision",
        "delivery",
        "review",
        "outcome",
        "transition_reason",
    ),
    "Operation": ("task", "run"),
}
GOVERNED_EXTENSIONS = {
    "Capability": ("adapter", "supported_operations"),
    "ActionIntent": ("step", "data_classification", "scope", "action_digest"),
    "ApprovalRequest": ("state", "approval_policy_digest"),
    "Approval": ("reason",),
    "Execution": ("reason", "owner", "lease_expires_at", "compensates", "output"),
    "Receipt": ("expected_effect", "comparison"),
}
PRESENCE_FLAGS = {
    ("Budget", "unlimited"),
    ("Reservation", "late"),
    ("Reservation", "overrun"),
    ("RetrievalPlan", "history"),
}


@st.composite
def present_budget_field(draw, model, name):
    if (model.__name__, name) in PRESENCE_FLAGS:
        return True
    schema = shape(model)
    field = schema["properties"][name]
    if "anyOf" in field:
        field = draw(st.sampled_from([c for c in field["anyOf"] if c.get("type") != "null"]))
    if name == "level":
        return draw(st.sampled_from(("tenant", "stage")))
    if field.get("type") == "array":
        return [field_value(draw, field["items"], schema.get("$defs", {}))]
    return field_value(draw, field, schema.get("$defs", {}))


@st.composite
def present_retrieval_field(draw, model, name):
    if name == "history":
        return True
    if name == "method_scores":
        return [
            [draw(st.sampled_from(("lexical", "vector"))), draw(st.sampled_from((0.25, 0.5, 0.75)))]
        ]
    if name == "standing":
        return [draw(st.sampled_from(("expired", "revoked", "superseded")))]
    schema = shape(model)
    item = schema["properties"][name]
    if "anyOf" in item:
        item = next(choice for choice in item["anyOf"] if choice.get("type") != "null")
    if item.get("type") == "integer":
        return draw(st.integers(1, 9))
    return field_value(draw, item, schema.get("$defs", {}))


def identifier(draw, prefix):
    bits = draw(st.integers(min_value=0, max_value=(1 << 60) - 1))
    return f"{prefix}_{UUID(int=(7 << 76) | (2 << 62) | bits)}"


def reference(draw):
    kind, prefix = draw(st.sampled_from((("task", "tsk"), ("source", "src"), ("artifact", "art"))))
    return {
        "id": identifier(draw, prefix),
        "kind": kind,
        "tenant": "workshop",
        "revision": draw(st.integers(1, 5)),
    }


def instant(draw):
    return (INSTANT + timedelta(seconds=draw(st.integers(0, 10000)))).isoformat()


@cache
def shape(model):
    return model.model_json_schema()


def field_value(draw, schema, definitions):
    if schema.get("$ref") == "#/$defs/Ref" and "properties" in schema:
        role = schema["properties"]
        return {
            "id": identifier(draw, role["id"]["pattern"].split("_")[0].removeprefix("^")),
            "kind": role["kind"]["const"],
            "tenant": "workshop",
            "revision": draw(st.integers(1, 5)),
        }
    if "$ref" in schema:
        return field_value(draw, definitions[schema["$ref"].split("/")[-1]], definitions)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return draw(st.sampled_from(schema["enum"]))
    if choices := schema.get("anyOf") or schema.get("oneOf"):
        return field_value(draw, draw(st.sampled_from(choices)), definitions)
    kind = schema.get("type")
    if kind == "object":
        if "properties" in schema:
            return object_value(draw, schema, definitions)
        return {"note": draw(WORDS), "measurement": draw(st.integers(-2, 2))}
    if kind == "array":
        if "prefixItems" in schema:
            return [field_value(draw, item, definitions) for item in schema["prefixItems"]]
        minimum = schema.get("minItems", 0)
        return [
            field_value(draw, schema["items"], definitions)
            for _ in range(draw(st.integers(minimum, max(minimum, 1))))
        ]
    if kind == "integer":
        return draw(st.integers(schema.get("minimum", 0), 9))
    if kind == "number":
        return draw(st.sampled_from((0, 0.5, 1)))
    if kind == "boolean":
        return draw(st.booleans())
    if kind == "null":
        return None
    if schema.get("format") == "date-time":
        return instant(draw)
    if schema.get("pattern", "").startswith("^secret:"):
        return "secret://env/sample"
    if schema.get("pattern", "").startswith("^(0|[1-9]"):
        return str(draw(st.decimals(min_value=0, max_value=10, places=3)))
    if schema.get("pattern", "").startswith("^sha256:"):
        return digest(draw(WORDS))
    return draw(WORDS)


def object_value(draw, schema, definitions):
    name = schema["title"]
    if name == "AnswerSpan":
        start = draw(st.integers(0, 9))
        return {"start": start, "end": start + draw(st.integers(0, 9))}
    if name == "NumericRule":
        operations = draw(
            st.lists(
                st.sampled_from(("sum", "difference", "product", "quotient", "mean")),
                min_size=1,
                unique=True,
            )
        )
        operands = draw(
            st.lists(st.sampled_from(("/first", "/second", "/third")), min_size=1, unique=True)
        )
        rounding = draw(st.sampled_from(("exact", "half_even")))
        return dict(
            operations=operations,
            operands=operands,
            unit="/unit",
            rounding=rounding,
            places=draw(st.integers(0, 100)) if rounding == "half_even" else None,
            tolerance=str(draw(st.decimals(min_value=0, max_value=10, places=3))),
        )
    if name == "BlankAnswer":
        raw = draw(st.sampled_from(("", "   ", "\t", "\r\n", "\u2002")))
        encoded = raw.encode()
        return dict(
            raw_answer=raw,
            raw_digest="sha256:" + sha256(encoded).hexdigest(),
            byte_count=len(encoded),
        )
    if name == "Ref":
        return reference(draw)
    if name == "TypedPayload":
        return dict(
            type_id="conversation",
            type_revision=1,
            content={
                "session_ref": draw(WORDS),
                "turn_ref": draw(WORDS),
                "message_ref": reference(draw),
            },
        )
    if name == "BudgetQuantity":
        dimension = draw(st.sampled_from(("tokens", "calls", "bytes", "seconds", "cost")))
        return dict(
            dimension=dimension,
            unit="USD" if dimension == "cost" else dimension,
            value="0.014" if dimension == "cost" else draw(st.integers(0, 9)),
        )
    if name == "BudgetObservation":
        basis = draw(st.sampled_from(("actual", "estimated", "unknown")))
        return dict(
            basis=basis,
            quantity=None
            if basis == "unknown"
            else object_value(draw, definitions["BudgetQuantity"], definitions),
        )
    if name == "TokenUsage":
        basis = draw(st.sampled_from(("actual", "estimated", "unknown")))
        return dict(basis=basis, count=None if basis == "unknown" else draw(st.integers(0, 8)))
    if name == "ObservationCost":
        basis = draw(st.sampled_from(("actual", "estimated", "unknown")))
        quoted = basis != "unknown" or draw(st.booleans())
        return dict(
            basis=basis,
            amount=None
            if basis == "unknown"
            else str(draw(st.decimals(min_value=0, max_value=10, places=8))),
            currency="EUR" if quoted else None,
            effective="2025-01-01" if quoted else None,
        )
    if name == "DirectModelInput":
        operation = draw(st.sampled_from(("embedding", "completion", "token_count")))
        data = {"operation": operation}
        if operation == "embedding":
            field = draw(st.sampled_from(("segments", "retrieval_plan")))
            data[field] = field_value(draw, schema["properties"][field], definitions)
        return data
    if name == "Validity":
        start = instant(draw)
        end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
        return dict(
            valid_from=start,
            recorded_at=start,
            valid_until=draw(st.sampled_from((None, end))),
            superseded_at=draw(st.sampled_from((None, end))),
        )
    model = MODELS[name]
    data = {}
    for key, field in schema["properties"].items():
        if key == "digest":
            continue
        if key not in schema.get("required", ()) and not draw(st.booleans()):
            continue
        if key == "id":
            data[key] = identifier(draw, model.prefix)
        elif key == "tenant":
            data[key] = "workshop"
        elif key == "payload_schema":
            data[key] = {"type": "object", "properties": {"label": {"type": "string"}}}
        else:
            data[key] = field_value(draw, field, definitions)
    if name == "VerifierResult":
        data["applies"] = data["outcome"] is not None
    if name == "SelectedKnowledge":
        # A used slot names its item, a refused one its reason, an empty one neither.
        kept = {"used": "item", "refused": "reason"}.get(data["outcome"])
        for key in {"item", "reason", "decision"} - {kept}:
            data.pop(key, None)
        if kept is not None:
            options = [c for c in schema["properties"][kept]["anyOf"] if c.get("type") != "null"]
            data[kept] = field_value(draw, options[0], definitions)
    if name == "ClaimAssessment" and data["outcome"] == "supported":
        data.pop("gap_witness", None)
        witness = {
            "id": identifier(draw, "evd"),
            "kind": "evidence",
            "tenant": "workshop",
            "revision": 1,
        }
        data.update(
            witnesses=[witness],
            identity_matches=True,
            authoritative=True,
            final_in_force=True,
            conclusion_supported=True,
            competing_evidence=[],
        )
    if name == "ApprovalRequest":
        data["approvers"] = [f"reviewer-{i}" for i in range(data["quorum"])]
    if model is Requirement:
        data["predicate"] = (
            {"field": "objective", "operator": "eq", "operand": draw(WORDS)}
            if data["priority"] == "conditional"
            else None
        )
    if model is KnowledgeTransition:
        previous, current = draw(
            st.sampled_from(
                [
                    (old, new)
                    for old, targets in MACHINES["knowledge"].edges.items()
                    for new in targets
                ]
            )
        )
        data.update(previous=previous, current=current)
    if model is Delivery:
        data["delivered_answer"] = {
            "released": data["raw_answer"],
            "qualified": draw(WORDS),
            "escalated": None,
            "withheld": None,
        }[data["disposition"]]
    if model is Event:
        data.update(
            type="eaief.task.received_to_scoped.v1",
            source="urn:example:workshop",
            subject=identifier(draw, "tsk"),
            data={
                "kind": "transition",
                "previous": "received",
                "current": "scoped",
                "reason": draw(WORDS),
            },
        )
    if name == "ModelChunk" and data.get("validation") is not None:
        data["validation"] = "validated" if data["final"] else "unvalidated"
    if name == "ModelCallDetails" and data.get("output_complete") is not None:
        data["output_complete"] = data["state"] == "completed"
    if name == "ModelCallDetails" and data["state"] == "incomplete":
        if data.get("total_tokens") is not None:
            data["total_tokens"] = {"basis": "unknown", "count": None}
        data.update(
            prompt_tokens={"basis": "unknown", "count": None},
            completion_tokens={"basis": "unknown", "count": None},
            tool_calls=[],
            attempts=[],
            finish_reason=None,
            reported_model=None,
            cost={"basis": "unknown", "amount": None, "currency": None, "effective": None},
        )
    return data


@st.composite
def present_catalogue_field(draw, model, field):
    schema = shape(model)
    choices = schema["properties"][field]["anyOf"]
    present = next(choice for choice in choices if choice.get("type") != "null")
    return field_value(draw, present, schema["$defs"])


@st.composite
def wire_instance(draw, model):
    schema = shape(model)
    wire = object_value(draw, schema, schema.get("$defs", {}))
    if model is ModelInputRecord:
        wire.pop("direct", None)
        wire["context"] = draw(present_retrieval_field(model, "context"))
    if model is ModelObservation:
        # Generate the complete current wire shape. Stored pre-journal examples cover absence.
        for name in ("egress_decision", "call"):
            wire[name] = draw(present_retrieval_field(model, name))
        if wire["call"]["state"] == "incomplete":
            wire["output"] = None
    if model.__name__ == "SufficiencyReport":
        wire["profile"] = draw(present_budget_field(model, "profile"))
        wire.pop("unevaluated_reason", None)
        if wire["decision"] == "ready":
            wire.update(gaps=[], conditions=[])
        if wire["decision"] == "conditional" and not wire["conditions"]:
            wire["conditions"] = [draw(WORDS)]
    if model is Tombstone:
        # The complete current shape carries a position. Legacy absence has a separate wire oracle.
        wire["position"] = draw(WORDS)
    for field in BUDGET_EXTENSIONS.get(model.__name__, ()):
        wire[field] = draw(present_budget_field(model, field))
    for field in (
        *VERIFICATION_EXTENSIONS.get(model.__name__, ()),
        *GOVERNED_EXTENSIONS.get(model.__name__, ()),
        *KNOWLEDGE_EXTENSIONS.get(model.__name__, ()),
        *WORKFLOW_EXTENSIONS.get(model.__name__, ()),
    ):
        wire[field] = draw(present_budget_field(model, field))
    if model.__name__ == "ClaimAssessment" and wire["outcome"] == "supported":
        wire.update(witnesses=[], final_in_force=False)
    for field in CONTEXT_EXTENSIONS.get(model.__name__, ()):
        wire[field] = draw(present_budget_field(model, field))
    if model.__name__ == "SufficiencyReport" and wire["decision"] in {"conditional", "ready"}:
        for assessment in wire["assessments"]:
            if assessment["hard"]:
                assessment["gap"] = None
                if assessment["state"] == "gap":
                    assessment["state"] = "satisfied"
    for field in CATALOGUE_EXTENSIONS.get(model, ()):
        wire[field] = draw(present_catalogue_field(model, field))
    for field in RETRIEVAL_EXTENSIONS.get(model, ()):
        wire[field] = draw(present_retrieval_field(model, field))
    return wire
