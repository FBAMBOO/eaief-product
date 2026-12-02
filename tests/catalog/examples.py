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
                        },
                    }
                )
            ),
        )
        return self

    async def source(self, records, subjects, predicate, *, ceiling="public", binding=None):
        w = self.world
        ref = await self.sources.register(
            w.request(),
            w.target("source", "src"),
            "memory",
            self.configuration(records),
            {},
            AuthorityScope(domain="Workshop", subjects=tuple(subjects), predicates=(predicate,)),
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
