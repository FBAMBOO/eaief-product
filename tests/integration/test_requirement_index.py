"""Count decoded evidence revisions and candidate pointers in the two tenant stores."""

from dataclasses import asdict

import pytest
from sqlalchemy import func, insert, select

from eaief.adapters.storage.catalogue import SQLCatalogueData
from eaief.adapters.storage.records import RevisionRepository, revision_values, wire
from eaief.adapters.storage.schema import catalogue_indexes, revisions
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.refs import Ref
from eaief.model import Evidence, InformationObject, JsonObject, Source
from eaief.ports import transaction
from eaief.ports.catalogue_storage import claim_key, micros
from eaief.services.catalog.bindings import make_evidence
from eaief.services.catalog.derivation import binding_key
from tests.catalog.examples import builtin_binding, finding
from tests.integration.test_entity_candidates import entity
from tests.integration.test_requirement_evidence import declared
from tests.perf.test_catalogue_scale import ingest_archive
from tests.requirements.examples import gate, register, requirement, source, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05"),
    pytest.mark.case("T-AC05-R"),
]


async def index_archive(w, catalog, number):
    """Bulk-load the canonical projections of captured, registered English array members."""
    binding = builtin_binding(w.ctx.tenant, "entity")
    at = w.database.clock.now()
    items = {}
    for i in range(number):
        name = ("North station", "Remote station")[i % 2]
        record = dict(
            subjects=[name],
            predicate="entity",
            status=("draft", "final")[i % 2],
            conclusion=dict(local_key=f"other-key-{i}", namespace="rail", display_name=name),
            valid_from=at.isoformat(),
        )
        items.setdefault(f"stations-{i // 250}", []).append(record)
    src = await catalog.source(
        items, ("North station", "Remote station"), "entity", binding=binding
    )
    await ingest_archive(catalog, src)
    address = binding_key(src, binding.type_key)
    async with transaction(w.database.store, w.ctx) as unit:
        db = unit.scope.db
        before = await db.scalar(
            select(func.count())
            .select_from(revisions)
            .filter_by(tenant=w.ctx.tenant, model="Evidence")
        )
        scope = (await (await unit.repository(Source)).get(src)).authority
        for obj in await (await unit.repository(InformationObject)).list():
            if obj.provenance.source != src:
                continue
            path = obj.provenance.locator
            objref = Ref("information", obj.id, obj.revision, obj.tenant)
            versions, history, pointers = [], [], []
            for index, raw in enumerate(items[path.removesuffix(".json")]):
                local = raw["conclusion"]["local_key"]
                ev = make_evidence(
                    binding,
                    raw,
                    obj,
                    objref,
                    scope,
                    w.service.ids.new("evd"),
                    w.ctx.principal,
                    at,
                    f"{path}#/{index}",
                )
                versions.append(revision_values(ev, wire(ev)))
                history.append(
                    dict(
                        tenant=obj.tenant,
                        identifier=ev.id,
                        binding=address,
                        object_id=obj.id,
                        claim=claim_key(ev.subjects, ev.predicate),
                        predicate=ev.predicate,
                        valid_from=micros(at),
                        recorded_at=micros(at),
                    )
                )
                pointer = dict(
                    tenant=obj.tenant,
                    key=digest(local),
                    identifier=ev.id,
                    recorded_at=micros(at),
                    document=canonical_json(
                        dict(
                            name=ev.subjects[0],
                            key=local,
                            witness=asdict(Ref("evidence", ev.id, 1, obj.tenant)),
                        )
                    ),
                )
                pointers.append(pointer | {"kind": "gate-entity-candidate"})
                if ev.record_status == "final":
                    pointers.append(pointer | {"kind": "entity"})
            await db.execute(insert(revisions), versions)
            await db.execute(insert(catalogue_indexes["catalogue_evidence"]), history)
            await db.execute(insert(catalogue_indexes["catalogue_records"]), pointers)
            await db.execute(
                insert(catalogue_indexes["catalogue_positions"]).values(
                    tenant=obj.tenant, binding=address, subject=obj.id, sequence=1, withheld=False
                )
            )
        after = await db.scalar(
            select(func.count())
            .select_from(revisions)
            .filter_by(tenant=w.ctx.tenant, model="Evidence")
        )
        assert after - before == number


async def test_gate_reads_same_evidence_with_two_thousand_unrelated_records(world, monkeypatch):
    w = world
    catalog, service = await workshop(w)
    await entity(w, catalog, "North station", "station-17")
    await source(catalog, {"finding": finding(("North", "South"), True)}, ("North", "South"))
    at = catalog.later()
    task = w.target("task", "tsk")
    members = (
        requirement(w),
        declared(
            w, "eaief.entity", "entity", ("station",), ("North station",), entity_mapping=True
        ),
    )
    s = spec(w, fields=JsonObject({"left": "North", "right": "South", "station": "station-17"}))
    await register(w, service, task, s, members)
    cmd = gate(w, task)

    async def measure():
        counts = [0, 0]
        read = RevisionRepository._read
        claims, entries = SQLCatalogueData.claim_candidates, SQLCatalogueData.entries

        async def decoded(repo, row):
            counts[0] += int(repo.model is Evidence)
            return await read(repo, row)

        async def by_claim(data, *args):
            values = await claims(data, *args)
            counts[1] += len(values)
            return values

        async def by_key(data, kind, *args):
            values = await entries(data, kind, *args)
            if kind == "gate-entity-candidate":
                counts[1] += len(values)
            return values

        with monkeypatch.context() as patch:
            patch.setattr(RevisionRepository, "_read", decoded)
            patch.setattr(SQLCatalogueData, "claim_candidates", by_claim)
            patch.setattr(SQLCatalogueData, "entries", by_key)
            report = await service.evaluate(w.request(), cmd, as_of=at, known_at=at)
        return report, counts

    before, first = await measure()
    await index_archive(w, catalog, 2000)
    after, second = await measure()
    print(
        f"scale backend={w.database.name} unrelated=0,2000 evidence_reads={first[0]},{second[0]} candidate_pointers={first[1]},{second[1]} decisions={before.decision},{after.decision}"
    )
    assert first == second and first[0] >= 2 and first[1] == 2
    assert before == after and after.decision == "ready" and len(after.evidence) == 2
