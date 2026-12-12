"""Independent synthetic instrument with durable observable calls and effects."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Receipt
from eaief.ports.tool_dispatch import ToolOutcomeUnknown, ToolTargetRefused, handoff
from tests.storage.examples import changed


class Instrument:
    def __init__(self, path, evidence, examples, *, honor_fence=True):
        self.path, self.evidence, self.examples = path, evidence, examples
        self.honor_fence = honor_fence
        self.before = None
        self.after = None
        self.mode = "normal"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls (phase, execution, action_key, fence, target)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS effects (execution, action_key, observed, target)"
            )

    def calls(self, execution):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT phase FROM calls WHERE execution=? ORDER BY rowid", (execution,)
            ).fetchall()

    def effect_count(self, execution):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT COUNT(*) FROM effects WHERE execution=?", (execution,)
            ).fetchone()[0]

    async def exchange(self, hand, idempotent):
        if self.before:
            await self.before(hand)
        exe, intent = hand.execution, hand.intent
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            maximum = db.execute(
                "SELECT max(fence) FROM calls WHERE target=?", (intent.target.id,)
            ).fetchone()[0]
            if self.honor_fence and maximum is not None and maximum > hand.fence:
                raise ToolOutcomeUnknown()
            db.execute(
                "INSERT INTO calls VALUES (?, ?, ?, ?, ?)",
                (hand.phase, exe.id, hand.idempotency_key, hand.fence, intent.target.id),
            )
            if hand.phase in ("submit", "compensate", "replay") and self.mode not in (
                "refuse",
                "no_effect",
                "replay_needed",
            ):
                existing = db.execute(
                    "SELECT 1 FROM effects WHERE action_key=?", (hand.idempotency_key,)
                ).fetchone()
                if existing is None or not idempotent:
                    observed = digest({"accepted": intent.parameters.unpack()["reading"]})
                    db.execute(
                        "INSERT INTO effects VALUES (?, ?, ?, ?)",
                        (exe.id, hand.idempotency_key, observed, intent.target.id),
                    )
            observed = db.execute(
                "SELECT observed FROM effects WHERE execution=? ORDER BY rowid DESC LIMIT 1",
                (exe.id,),
            ).fetchone()
        if self.after:
            await self.after(hand)
        if self.mode == "refuse" and hand.phase == "submit":
            raise ToolTargetRefused(JsonObject({"refusal": "instrument closed"}))
        if self.mode in ("lost_reply", "replay_needed") and hand.phase in (
            "submit",
            "replay",
            "compensate",
        ):
            raise ToolOutcomeUnknown()
        if hand.phase == "readback" and self.mode == "replay_needed":
            raise ToolOutcomeUnknown()
        if hand.phase == "readback":
            return Receipt(
                **self.examples.envelope("rcp"),
                execution=Ref("execution", exe.id, exe.revision, exe.tenant),
                observed_at=self.examples.clock.now(),
                effect_digest=observed[0] if observed else digest({"absent": True}),
                evidence=(self.evidence,),
                comparison="match" if observed else "absent",
            )
        return changed(exe, state="business_completed", output={"value": "Recorded"})


@dataclass
class SimulatedTool:
    capability: object
    instrument: object = None
    grant: object = None

    def bind(self, grant, /):
        return replace(self, grant=grant)

    async def describe(self, context):
        return self.capability

    async def _transfer(self, payload):
        return await self.instrument.exchange(payload, self.capability.supports_idempotency)

    async def submit(self, context, intent, fence):
        return await handoff(
            self.grant, context, "submit", intent=intent, fence=fence, transfer=self._transfer
        )

    async def status(self, context, execution):
        return await handoff(
            self.grant, context, "status", execution=execution, transfer=self._transfer
        )

    async def readback(self, context, execution):
        return await handoff(
            self.grant, context, "readback", execution=execution, transfer=self._transfer
        )

    async def cancel(self, context, execution):
        return await handoff(
            self.grant, context, "cancel", execution=execution, transfer=self._transfer
        )

    async def compensate(self, context, execution, intent):
        return await handoff(
            self.grant,
            context,
            "compensate",
            execution=execution,
            intent=intent,
            transfer=self._transfer,
        )
