"""Check direct and historical model input forms at the JSON, model and storage boundaries."""

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from eaief.adapters.storage.records import wire
from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, ModelInputRecord, ModelObservation
from eaief.model.contracts import contract_bundle
from eaief.ports import transaction
from tests.policy.examples import permit
from tests.storage.examples import context

pytestmark = [pytest.mark.contract, pytest.mark.ac("WP08-A4"), pytest.mark.case("input-forms")]
STORED = Path(__file__).resolve().parents[1] / "providers" / "stored-context-input-v3.json"


def source(**changes):
    row = json.loads(STORED.read_bytes())
    del row["digest"], row["context"]
    return row | changes


def decode(value):
    return ModelInputRecord.model_validate_json(json.dumps(value))


def test_wire_and_model_each_refuse_missing_ambiguous_and_copied_inputs():
    validator = Draft202012Validator({**contract_bundle(), "$ref": "#/$defs/ModelInputRecord"})
    historic = json.loads(STORED.read_bytes())
    completion = source(direct={"operation": "completion"})
    embedding = source(direct={"operation": "embedding"}, observed_input=None)
    for candidate in [
        source(),
        source(context=None),
        completion | {"context": historic["context"]},
        completion | {"context": None},
        completion | {"observed_input": None},
        embedding | {"observed_input": "This heading must stay at the source."},
        embedding | {"input_digest": None},
    ]:
        # Supply the historical digest only to the schema, which describes stored envelopes.
        assert not validator.is_valid(candidate | {"digest": historic["digest"]})
        with pytest.raises(InvalidValue):
            decode(candidate)
        for allowed in [completion, embedding, historic]:
            value = decode(allowed)
            assert validator.is_valid(value.model_dump(mode="json"))
            assert decode(json.loads(value.model_dump_json())) == value


def test_direct_embedding_identifies_ordered_same_tenant_segments_or_the_query_plan():
    base = json.loads(STORED.read_bytes())["context"]
    segment = {
        "kind": "information",
        "id": base["id"].replace("ctx_", "obj_"),
        "revision": 1,
        "tenant": base["tenant"],
    }
    plan = segment | {"kind": "retrieval_plan", "id": base["id"].replace("ctx_", "rtp_")}
    two = [{"object_ref": segment, "locator": loc} for loc in ("line:2", "line:1")]

    def record(**fields):
        return decode(source(direct={"operation": "embedding", **fields}, observed_input=None))

    for invalid in (
        {"segments": [two[0] | {"object_ref": segment | {"tenant": "another-workshop"}}]},
        {"retrieval_plan": plan | {"tenant": "another-workshop"}},
        {"segments": two, "retrieval_plan": plan},
        {"segments": [{"object_ref": plan, "locator": "line:1"}]},
    ):
        with pytest.raises(InvalidValue):
            record(**invalid)
        assert [part.locator for part in record(segments=two).direct.segments] == [
            "line:2",
            "line:1",
        ]
        assert record(retrieval_plan=plan).direct.retrieval_plan.id == plan["id"]
    with pytest.raises(InvalidValue):
        decode(source(direct={"operation": "completion", "segments": two}))
    assert (
        decode(source(direct={"operation": "completion"})).observed_input
        == source()["observed_input"]
    )


@pytest.mark.anyio
async def test_stored_context_backed_bytes_and_digest_survive(database):
    old = STORED.read_bytes()
    assert (
        hashlib.sha256(old).hexdigest()
        == "6a7333a1d1fb34b04dfb8754ff80e6e2c63d2e9eccd1adf45770127452cb57bc"
    )
    value = ModelInputRecord.model_validate_json(old)
    assert value.digest == "sha256:071504c64f8381bca716a01a06deb1327f4e8b20cc7423b4670fe15c86192f11"
    ctx = context(value.tenant)
    ref = Ref("other_registered", value.id, value.revision, value.tenant)
    async with transaction(database.store, ctx) as unit:
        await (await unit.repository(ModelInputRecord)).append(value, 0)
    async with transaction(database.store, ctx, write=False) as unit:
        stored = await (await unit.repository(ModelInputRecord)).get(ref)
        assert wire(stored) == old and stored.digest == value.digest


@pytest.mark.anyio
async def test_direct_observation_resolves_its_own_tenant_egress_decision(world):
    w = world
    dest = w.target(prefix="dst")
    await w.install(
        permit("egress.*"),
        permit("catalogue.read", id="permit-read"),
        destinations={dest.id: "public"},
    )
    decision = await w.service.enforce(
        w.request(), "egress.model", dest, attributes=JsonObject({"classification": "public"})
    )
    at = w.database.clock.now()

    def envelope(model):
        return dict(
            id=w.service.ids.new(model.prefix),
            tenant=w.ctx.tenant,
            revision=1,
            created_at=at,
            created_by=w.ctx.principal,
        )

    def ref(kind, row):
        return Ref(kind, row.id, row.revision, row.tenant)

    source_row = ModelInputRecord(
        **envelope(ModelInputRecord),
        direct={"operation": "completion"},
        observed_at=at,
        observed_input="Which permit?",
        input_digest=digest("Which permit?"),
        unobservable=(),
    )
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(ModelInputRecord)).append(source_row, 0)
    fields = dict(
        **envelope(ModelObservation),
        model="workshop-completion",
        input_record=ref("other_registered", source_row),
        output="Workshop permit.",
        unobservable=(),
    )
    allowed = ref("policy_decision", decision)
    other_action = await w.service.enforce(w.request(), "catalogue.read", dest)
    wrong_tenant = Ref("policy_decision", allowed.id, 1, "other-workshop")
    for missing in [
        {},
        {"egress_decision": w.target(kind="policy_decision", prefix="pol")},
        {"egress_decision": wrong_tenant},
        {"egress_decision": ref("policy_decision", other_action)},
    ]:
        with pytest.raises((InvalidValue, MissingRecord)):
            async with transaction(w.database.store, w.ctx) as unit:
                await (await unit.repository(ModelObservation)).append(
                    ModelObservation(**fields, **missing), 0
                )
        async with transaction(w.database.store, w.ctx, write=False) as unit:
            assert await (await unit.repository(ModelObservation)).list() == ()
    observed = ModelObservation(**fields, egress_decision=allowed)
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(ModelObservation)).append(observed, 0)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        recovered = await (await unit.repository(ModelObservation)).get(
            ref("model_observation", observed)
        )
        assert recovered.egress_decision == allowed
        assert (
            await (await unit.repository(ModelInputRecord)).get(recovered.input_record)
            == source_row
        )
