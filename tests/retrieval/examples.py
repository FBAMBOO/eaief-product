"""Replay the same stored input bytes, including identities and query instants, on both stores."""

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import (
    IndexEntry,
    InformationObject,
    JsonObject,
    Provenance,
    TypedPayload,
    Validity,
)
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.ports import transaction
from eaief.ports.source_storage import source_data
from eaief.services.admin import Identity, generate_key
from eaief.services.policy import Enforcement, Policies
from eaief.services.sources.objects import Head, ObjectWriter, save_head
from tests.policy.examples import World, permit
from tests.storage.examples import context


def raw_inputs():
    return json.loads(Path(__file__).with_name("lexical-cases.json").read_bytes())


def identifier(prefix, number):
    return f"{prefix}_00000000-0000-7000-8000-{number:012x}"


def ref(tenant, number, revision=1):
    return Ref("information", identifier("obj", number), revision, tenant)


async def workshop(database, number):
    ctx = context(identifier("ten", number), identifier("pri", number))
    service = Enforcement(database.store, database.clock, lambda: BuiltinEngine(database.clock))
    identity = Identity(service)
    key = generate_key()
    initial = await identity.bootstrap(
        ctx, "Sample archive", "Public reader", registration=key.registration
    )
    w = World(
        database,
        service,
        identity,
        Policies(service),
        ctx,
        initial.tenant,
        initial.principal,
        key,
    )
    await w.install(permit("retrieval.query"))
    return w


async def store_documents(w, documents, *, publish=False):
    """Write true object revisions and authoritative heads; leave the search projection alone."""
    entries = []
    ctx = w.ctx
    now = w.database.clock.now()
    async with transaction(w.database.store, ctx) as unit:
        repository = await unit.repository(InformationObject)
        data = await source_data(unit)
        for d in documents:
            source = Ref("source", identifier("src", 1), 1, ctx.tenant)
            path = f"manuals/{d['id']}.txt"
            locator = "line:1"
            acl = tuple(ctx.principal if name == "reader" else name for name in d.get("acl", []))
            prov = Provenance(
                source=source,
                snapshot=Ref("other_registered", identifier("snp", 1), 1, ctx.tenant),
                access_decision=Ref("policy_decision", identifier("pol", 1), 1, ctx.tenant),
                locator=path,
                retrieved_at=now,
                content_digest=digest(d["text"]),
            )
            first_revision = d.get("revision", 1)
            for revision in range(first_revision, d.get("head_revision", first_revision) + 1):
                target = ref(ctx.tenant, d["id"], revision)
                obj = InformationObject(
                    id=target.id,
                    tenant=ctx.tenant,
                    revision=revision,
                    created_at=now,
                    created_by=ctx.principal,
                    subjects=(),
                    provenance=prov,
                    classification=d.get("classification", "public"),
                    acl=acl,
                    validity=Validity(
                        valid_from=datetime.fromisoformat(d["start"]) if "start" in d else now,
                        valid_until=datetime.fromisoformat(d["until"]) if "until" in d else None,
                        recorded_at=now,
                    ),
                    epistemic_status=EpistemicStatus.OBSERVED,
                    lifecycle_status=LifecycleStatus(d.get("state", "raw")),
                    payload=TypedPayload(
                        type_id=SOURCE_DOCUMENT,
                        type_revision=1,
                        content=JsonObject(
                            {
                                "media_type": "text/plain",
                                "segments": d.get(
                                    "segments",
                                    [{"locator": locator, "text": d["text"], "trust": "untrusted"}],
                                ),
                            }
                        ),
                    ),
                )
                if publish:
                    writer = ObjectWriter(ctx, w.service.ids, source, prov.access_decision, now)
                    await writer.append(unit, obj, "Synthetic captured revision.")
                else:
                    await repository.append(obj, revision - 1)
            await save_head(
                data,
                source,
                Head(
                    locator=path,
                    object_ref=target,
                    address=prov.content_digest,
                    deleted=d.get("deleted", False),
                    withheld=d.get("withheld", False),
                ),
            )
            # The projection supplies no authority. All entries deliberately carry the same empty ACL.
            entries.append(
                IndexEntry(
                    revision_ref=ref(ctx.tenant, d["id"], first_revision),
                    locator=locator,
                    text=d["text"],
                    acl=(),
                )
            )
    return tuple(entries)


def forged_context(w):
    return replace(w.ctx, attributes={"clearance": "restricted"}, roles=frozenset({"manager"}))
