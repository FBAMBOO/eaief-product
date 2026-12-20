"""Subprocess-only kill points. No adapter option or process variable controls a barrier."""

import asyncio
import json
import os
import signal
import sys
from datetime import datetime

from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import StorageConflict
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import Lease
from eaief.services.policy import Enforcement
from eaief.services.workflow import WorkflowAccess
from tests.workflow.examples import OPTIONS, pipeline


async def main():
    data = json.loads(sys.stdin.buffer.readline())
    service = RequestContext(**data["service"])
    # The run's principal reads and cancels; the coordinator only leases and resumes.
    requester = RequestContext(**data.get("requester", data["service"]))
    clock = ControllableClock(datetime.fromisoformat(data["now"]))
    db = (
        create_async_engine(
            data["url"],
            hide_parameters=True,
            connect_args={"server_settings": {"search_path": data["schema"]}},
        )
        if data["schema"]
        else database_engine(data["url"])
    )
    try:
        store = SQLStore(db, clock)
        policy = Enforcement(store, clock, lambda: BuiltinEngine(clock))

        def stop(point, ref):
            if point == data["point"]:
                print(point, flush=True)
                os.kill(os.getpid(), signal.SIGKILL)

        calls = []
        options = discover_plugins("eaief.workflow")["local"].factory(OPTIONS)
        stages = pipeline(calls, wait=None)
        if data["point"] == "intermediate" and data["lease"] is None:
            # Cancellation must inspect the same predecessor as the original worker.
            from tests.integration.test_workflow_processes import validation

            stages = validation()
        adapter = options.bind(WorkflowAccess(policy, (service,)), stages, barrier=stop)
        run = Ref(**data["run"]) if data["run"] else None
        print("ready", flush=True)
        if sys.stdin.buffer.readline() != b"go\n":
            raise ValueError("No start signal.")
        try:
            if "script" in data:
                from tests.workflow.restart import drive

                await drive(policy, service, data["script"], data["point"], stop)
                return
            if "dispatch" in data and "settlement" in data["dispatch"]:
                from eaief.model import TaskState
                from eaief.ports.workflow import Advance, Stage

                d = data["dispatch"]

                async def render(step):
                    raise AssertionError("Unexpected stage invocation")

                async def prepare(item):
                    async def step(_):
                        return Advance(
                            TaskState.VALIDATING,
                            outputs=((Ref(**d["settlement"]), d["digest"]),),
                            replan=True,
                        )

                    return step

                execution = options.bind(
                    WorkflowAccess(policy, (service,)),
                    tuple(Stage(**fields, apply=render, prepare=prepare) for fields in d["specs"]),
                    barrier=stop,
                )
                lease = Lease.model_validate_json(json.dumps(data["lease"]))
                await execution.advance(service, run, lease)
                raise AssertionError("Missed intermediate barrier")
            if "dispatch" in data:
                from tests.workflow.dispatch import dispatch

                lease = Lease.model_validate_json(json.dumps(data["lease"]))
                await dispatch(
                    policy, WorkflowAccess(policy, (service,)), lease, data["dispatch"], stop
                )
            elif data["point"] == "recover":
                op = await adapter.query(requester, run)
                for _ in range(len(adapter.stages)):
                    if op.status == "completed":
                        break
                    lease = await adapter.acquire(run, "replacement")
                    op = await adapter.resume(service, run, lease)
            elif data["point"] == "intermediate" and data["lease"] is None:
                op = await adapter.cancel(requester, run, "Withdraw the count")
            else:
                lease = Lease.model_validate_json(json.dumps(data["lease"]))
                op = await adapter.resume(service, run, lease)
            print(op.status, [name for name, _ in calls])
        except StorageConflict:
            print("stale", [name for name, _ in calls])
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
