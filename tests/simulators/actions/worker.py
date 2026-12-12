"""Run a fresh synthetic broker over the parent's durable store and instrument."""

import asyncio
import json
import os
import signal
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import Capability, ReconcileExecution, RequestCompensation, RequestExecution
from eaief.services.capabilities import CapabilityRegistry
from eaief.services.execution import ExecutionBroker
from eaief.services.planning import IntentAdmission, Planning
from eaief.services.policy import Enforcement
from tests.simulators.actions import Instrument, SimulatedTool
from tests.simulators.actions.scenario import instrument_route
from tests.storage.examples import Examples


async def fixture_document(world, scenario):
    ctx = world.request()
    tool = scenario.case.registry.tool(scenario.case.ref("adapter", scenario.case.manifest))
    database = world.database
    namespace = None
    if database.name == "postgres":
        async with database.store.engine.connect() as connection:
            namespace = (await connection.exec_driver_sql("SELECT current_schema()")).scalar_one()
    return {
        "context": {
            "tenant": ctx.tenant,
            "principal": ctx.principal,
            "roles": sorted(ctx.roles),
            "attributes": dict(ctx.attributes),
            "purpose": ctx.purpose,
            "request_id": ctx.request_id,
            "trace_id": ctx.trace_id,
            "control_mode": ctx.control_mode.value,
        },
        "at": database.clock.now().isoformat(),
        "schema": namespace,
        "instrument": str(scenario.instrument.path),
        "evidence": asdict(scenario.instrument.evidence),
        "destination": asdict(scenario.route.destination),
        "capability": tool.capability.model_dump(mode="json"),
        "adapter": asdict(scenario.case.ref("adapter", scenario.case.manifest)),
        "target": asdict(scenario.intent.target),
    }


async def main():
    data = json.loads(sys.stdin.buffer.readline())
    ctx = RequestContext(**data["context"])
    clock = ControllableClock(datetime.fromisoformat(data["at"]))
    url = os.environ.pop("EAIEF_FIXTURE_DATABASE")
    engine = (
        create_async_engine(
            url,
            connect_args={"server_settings": {"search_path": data["schema"]}},
            hide_parameters=True,
        )
        if data["schema"]
        else database_engine(url)
    )
    try:
        store = SQLStore(engine, clock)
        policy = Enforcement(store, clock, lambda: BuiltinEngine(clock))
        cap = Capability.model_validate_json(json.dumps(data["capability"]))
        cap_ref = Ref("capability", cap.id, cap.revision, cap.tenant)
        instrument = Instrument(
            Path(data["instrument"]), Ref(**data["evidence"]), Examples(clock, ctx)
        )
        instrument.mode = data["mode"]
        instrument.honor_fence = False
        registry = CapabilityRegistry(
            policy, {}, configured={Ref(**data["adapter"]): SimulatedTool(cap, instrument)}
        )

        def stop(point):
            if point.value == data["point"]:
                os.kill(os.getpid(), signal.SIGKILL)

        broker = ExecutionBroker(
            IntentAdmission(Planning(registry)),
            {(cap_ref, Ref(**data["target"])): instrument_route(Ref(**data["destination"]))},
            secrets={},
            after_commit=stop,
        )
        print("ready", flush=True)
        if sys.stdin.buffer.readline() != b"go\n":
            raise ValueError("The test driver did not release the worker.")
        action, raw = data["action"], json.dumps(data["command"])
        if action == "request":
            row = await broker.request(ctx, RequestExecution.model_validate_json(raw))
        elif action == "cancel":
            row = await broker.cancel(ctx, Ref(**data["command"]))
        elif action == "compensate":
            row = await broker.compensation(ctx, RequestCompensation.model_validate_json(raw))
        else:
            row = await broker.reconcile(
                ctx, ReconcileExecution.model_validate_json(raw), replay=data["replay"]
            )
        print(row.id, flush=True)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
