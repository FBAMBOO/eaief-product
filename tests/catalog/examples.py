"""Create registered sources and drive their normal ingestion and catalogue operations."""

import json
from datetime import timedelta

from eaief.model import AuthorityScope, JsonObject
from eaief.model.state_machines import SourceState
from eaief.services.catalog import Binding, Catalogue
from eaief.services.registry import Definition, TypeKey, TypeRegistry
from eaief.services.sources import Ingestion, Sources
from tests.policy.examples import permit


class Workshop:
    def __init__(self, world):
        self.world = world
        self.sources = Sources(world.service, {})
        self.catalogue = Catalogue(self.sources)
        self.key = TypeKey(tenant=world.ctx.tenant, name="workshop.finding", version="1.0")
        self.binding = Binding(
            type_key=self.key,
            input="json_object",
            subjects="subjects",
            predicate="predicate",
            conclusion="conclusion",
            status="status",
        )

    async def install(self):
        await self.world.install(permit("*"))
        await TypeRegistry(self.world.service).register(
            self.world.request(),
            self.key,
            Definition(
                payload_schema=JsonObject(
                    {
                        "type": "object",
                        "required": ["subjects", "predicate", "conclusion", "status"],
                        "properties": {
                            "subjects": {"type": "array"},
                            "predicate": {"type": "string"},
                            "conclusion": {},
                            "status": {"type": "string"},
                            "start": {"type": "string"},
                            "end": {},
                            "previous": {},
                        },
                    }
                )
            ),
        )
        return self

    async def source(
        self, records, subjects, predicate, *, ceiling="public", binding=None, domain="Workshop"
    ):
        w = self.world
        ref = await self.sources.register(
            w.request(),
            w.target("source", "src"),
            "memory",
            self.configuration(records),
            {},
            AuthorityScope(
                domain=domain,
                subjects=tuple(subjects),
                predicates=(predicate,) if isinstance(predicate, str) else tuple(predicate),
            ),
            ceiling,
        )
        for state in (SourceState.VALIDATED, SourceState.ACTIVE):
            ref = await self.sources.transition(w.request(), ref, state)
        await self.catalogue.register_binding(w.request(), ref, binding or self.binding)
        return ref

    @staticmethod
    def configuration(records):
        return JsonObject(
            {"records": {name + ".json": json.dumps(value) for name, value in records.items()}}
        )

    async def ingest(self, ref):
        await Ingestion(self.sources).run(self.world.request(), ref)

    async def derive(self, ref):
        return await self.catalogue.derive(self.world.request(), ref, self.key)

    def later(self):
        self.world.database.clock.advance(timedelta(seconds=1))
        return self.world.database.clock.now()

    async def resolve(self, subjects, predicate, at, known):
        return await self.catalogue.resolve(self.world.request(), subjects, predicate, at, known)


def finding(subjects=("kiln",), value="sealed", status="final"):
    return {
        "subjects": list(subjects),
        "predicate": "inspection",
        "conclusion": value,
        "status": status,
    }


def builtin_binding(tenant, name):
    return Binding(
        type_key=TypeKey(tenant=tenant, name="eaief." + name, version="1.0"),
        input="json_array",
        subjects="subjects",
        predicate="predicate",
        conclusion="conclusion",
        status="status",
        valid_from="valid_from",
        valid_until="valid_until",
    )


async def witnesses(world):
    from eaief.kernel.refs import Ref
    from eaief.model import Evidence
    from eaief.ports import transaction

    async with transaction(world.database.store, world.ctx, False) as unit:
        return [
            (e, Ref("evidence", e.id, 1, e.tenant))
            for e in await (await unit.repository(Evidence)).list()
        ]


async def local_source(w, root, subjects, predicates):
    world = w.world
    source = await w.sources.register(
        world.request(),
        world.target("source", "src"),
        "filesystem",
        JsonObject({"root": str(root)}),
        {},
        AuthorityScope(domain="Workshop", subjects=tuple(subjects), predicates=tuple(predicates)),
        "public",
    )
    for state in (SourceState.VALIDATED, SourceState.ACTIVE):
        source = await w.sources.transition(world.request(), source, state)
    return source


async def install_local_context(workshop, root, start):
    """A real optional model describing the fixture's metric, through the filesystem connector."""
    folder = root / "local-context"
    folder.mkdir()
    row = {
        "subjects": ["sample-count"],
        "predicate": "definition",
        "status": "final",
        "conclusion": {"terms": ["accepted"]},
        "valid_from": start.isoformat(),
    }
    (folder / "context.json").write_text(
        json.dumps({"version": 1, "definitions": [row], "relations": []}), encoding="utf-8"
    )
    source = await local_source(workshop, folder, ["sample-count"], ["definition"])
    received = await workshop.catalogue.import_semantic_model(
        workshop.world.request(), source, "context.json"
    )
    assert received.unpack()["definitions"] == 1
