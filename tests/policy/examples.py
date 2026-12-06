from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from functools import partial

import pytest
import yaml

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.refs import Ref
from eaief.model import PolicyAuditRecord, PolicyDecision
from eaief.ports import transaction
from eaief.services.admin import Identity, generate_key
from eaief.services.policy import Enforcement, Policies, default_bundle


@dataclass
class World:
    database: object
    service: Enforcement
    identity: Identity
    policies: Policies
    ctx: RequestContext
    tenant: Ref
    admin: Ref
    key: object

    def request(self, ctx=None):
        return replace(ctx or self.ctx, request_id=self.service.ids.new("req"))

    def target(self, kind="other_registered", prefix="obj"):
        return Ref(kind, self.service.ids.new(prefix), 1, self.ctx.tenant)

    async def issue_key(self, ctx, target, **kwargs):
        candidate = generate_key()
        receipt = await self.identity.issue_key(
            ctx, target, registration=candidate.registration, **kwargs
        )
        assert receipt.identifier == candidate.identifier
        return candidate

    async def authenticate(self, key, *, tenant=None):
        return await self.identity.authenticate(
            tenant or self.ctx.tenant,
            key,
            purpose="Review a synthetic document",
            request_id=self.service.ids.new("req"),
            trace_id=self.service.ids.new("trc"),
            control_mode=ControlMode.HYBRID,
        )

    async def install(self, *rules, lattice=None, destinations=None):
        bundle = default_bundle().unpack()
        bundle["rules"].extend(rules)
        if lattice is not None:
            bundle["lattice"] = lattice
        if destinations is not None:
            bundle["destinations"] = destinations
        address = await self.policies.install(self.request(), self.tenant, yaml.safe_dump(bundle))
        await self.policies.activate(self.request(), self.tenant, address)
        return address

    async def chain(self):
        async with transaction(self.database.store, self.ctx, write=False) as u:
            return await (await u.audit()).verify()

    async def evidence(self, identifier):
        async with transaction(self.database.store, self.ctx, write=False) as u:
            decision = await (await u.repository(PolicyDecision)).get(
                Ref("policy_decision", identifier, 1, self.ctx.tenant)
            )
            audits = await (await u.repository(PolicyAuditRecord)).list()
            (audit,) = [a for a in audits if a.decision.id == identifier]
            bundle = await (await u.security()).bundle(decision.policy_epoch)
            return decision, audit, bundle


@pytest.fixture
async def world(database):
    return await make_world(database)


async def make_world(database):
    """Create a governed tenant using the supplied isolated fixture database."""
    engine = Enforcement(database.store, database.clock, lambda: BuiltinEngine(database.clock))
    identity = Identity(engine)
    ctx = RequestContext(
        engine.ids.new("ten"),
        engine.ids.new("pri"),
        frozenset(),
        {},
        "Provision the workshop",
        engine.ids.new("req"),
        engine.ids.new("trc"),
        ControlMode.EAIEF_CONTROLLED,
    )
    key = generate_key()
    initial = await identity.bootstrap(
        ctx, "Workshop", "First curator", registration=key.registration
    )
    return World(
        database,
        engine,
        identity,
        Policies(engine),
        ctx,
        initial.tenant,
        initial.principal,
        key,
    )


@pytest.fixture
async def concurrent_policy(database):
    """Build a service with time for the cohort's real, serialized audit commits."""
    async with AsyncExitStack() as cleanup:
        store = database.store
        if database.name == "sqlite":
            # A native writer can wait on its connection while other calls commit.
            busy_ms = 20_000
            engine = database_engine(store.engine.url, timeout_ms=busy_ms)
            cleanup.push_async_callback(engine.dispose)
            store = SQLStore(engine, database.clock, timeout_ms=busy_ms)
        # These bounds guard stalled operations. Separate schedules exercise deadline expiry.
        yield partial(Enforcement, store, database.clock, timeout=30)


def permit(action, **more):
    return {"id": "permit-action", "effect": "permit", "action": action} | more
