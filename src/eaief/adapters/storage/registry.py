"""Grouped first-version inserts under the existing tenant writer and savepoint."""

import json

from sqlalchemy import insert, select

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import Event, JsonObject, TypeDefinition, Validation
from eaief.ports.registry_storage import TypeRegistration

from .connection import Scope
from .outbox import event_values
from .records import decode, revision_values, wire
from .schema import outbox, revisions, source_indexes


class SQLInitialTypes:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def latest(self, names: tuple[str, ...]) -> dict[str, JsonObject]:
        with self.scope.operation():
            table = source_indexes["type_versions"]
            rows = await self.scope.db.execute(
                select(table.c.owner, table.c.document).where(
                    table.c.tenant == self.scope.tenant,
                    table.c.key == "latest",
                    table.c.owner.in_(names),
                )
            )
            return {name: JsonObject(json.loads(raw)) for name, raw in rows}

    async def insert(self, registrations: tuple[TypeRegistration, ...]) -> None:
        with self.scope.operation(write=True):
            indexes: list[dict[str, object]]
            definitions, indexes, validations, notices = [], [], [], []
            for rows in registrations:
                record, validation, notice = rows.definition, rows.validation, rows.notice
                if (
                    record.revision != 1
                    or validation.revision != 1
                    or notice.subject != validation.id
                ):
                    raise InvalidValue(
                        "Expected a first type revision and its new validation stream."
                    )
                raw = wire(record)
                decode(TypeDefinition, raw, self.scope)
                definitions.append(revision_values(record, raw))
                document = canonical_json(rows.index.unpack())
                indexes.extend(
                    {
                        "tenant": self.scope.tenant,
                        "owner": record.type_id,
                        "key": key,
                        "document": document,
                    }
                    for key in ("latest", "v/1.0", "r/1")
                )
                raw = wire(validation)
                decode(Validation, raw, self.scope)
                validations.append(revision_values(validation, raw))
                raw = wire(notice)
                decode(Event, raw, self.scope)
                notices.append(event_values(notice, raw, 1))
            # First revisions and new validation streams use sequence one. Their primary keys
            # reject collisions, including a competing or inconsistent earlier installation.
            db = self.scope.db
            await db.execute(insert(revisions), definitions)
            await db.execute(insert(source_indexes["type_versions"]), indexes)
            await db.execute(insert(revisions), validations)
            await db.execute(insert(outbox), notices)
