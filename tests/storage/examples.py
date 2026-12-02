"""Independent, English synthetic inputs for store port tests."""

import json

import anyio

from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import AuditRecord, Command, Event, OriginalPrompt, RevisionNotice


def context(tenant="workshop", principal="curator"):
    return RequestContext(
        tenant,
        principal,
        frozenset({"editor"}),
        {"tags": ["public"]},
        "storage test",
        "request",
        "trace",
        ControlMode.HYBRID,
    )


class Examples:
    def __init__(self, clock, ctx):
        self.clock = clock
        self.ctx = ctx
        self.ids = IdGenerator(clock)
        self.subject = self.ids.new("tsk")

    def envelope(self, prefix):
        return dict(
            id=self.ids.new(prefix),
            tenant=self.ctx.tenant,
            revision=1,
            created_at=self.clock.now(),
            created_by=self.ctx.principal,
        )

    def prompt(self):
        return OriginalPrompt(**self.envelope("prm"), text="Which reading is final?")

    def command(self):
        return Command(**self.envelope("cmd"), idempotency_key="intake")

    def event(self):
        ref = Ref("task", self.subject, 1, self.ctx.tenant)
        return Event(
            **self.envelope("evt"),
            source="urn:example:workshop",
            subject=self.subject,
            type="eaief.task.received.v1",
            time=self.clock.now(),
            data=RevisionNotice(kind="revision", record=ref, evidence=(), reason="Intake"),
        )

    def audit(self, previous):
        return AuditRecord(
            **self.envelope("aud"),
            actor=self.ctx.principal,
            action="read",
            outcome="permitted",
            resource=Ref("task", self.subject, 1, self.ctx.tenant),
            decision=Ref("policy_decision", self.ids.new("pol"), 1, self.ctx.tenant),
            previous_digest=previous,
        )


def changed(record, **fields):
    raw = json.loads(record.model_dump_json())
    del raw["digest"]
    return type(record).model_validate_json(json.dumps(raw | fields))


def reference(record):
    return Ref("other_registered", record.id, record.revision, record.tenant)


async def bind_admin(connection, ctx):
    """Select the fixture tenant for owner-side corruption tests under forced RLS."""
    if connection.dialect.name == "postgresql":
        from sqlalchemy import text

        await connection.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": ctx.tenant})


async def together(count, run):
    release = anyio.Event()

    async def caller(index, *, task_status):
        task_status.started()
        await release.wait()
        await run(index)

    async with anyio.create_task_group() as group:
        for index in range(count):
            await group.start(caller, index)
        release.set()
