"""Optional client for a host's Temporal worker. The worker owns durable command acceptance."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from importlib import import_module
from importlib.metadata import version
from typing import Protocol

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.plugins import PluginManifest
from eaief.kernel.refs import Ref
from eaief.model import Lease, Operation, Task, TaskState, WorkflowSignal
from eaief.model.base import Text

from .records import ref

Authorize = Callable[[RequestContext, str, Ref], Awaitable[None]]


class Handle(Protocol):
    async def query(self, query: str, arg: object) -> object: ...
    async def execute_update(self, update: str, arg: object, *, id: str) -> object: ...


class Client(Protocol):
    async def start_workflow(
        self,
        workflow: str,
        arg: object,
        *,
        id: str,
        task_queue: str,
        id_reuse_policy: object,
        id_conflict_policy: object,
    ) -> Handle: ...
    def get_workflow_handle(self, workflow_id: str) -> Handle: ...


class Options(BaseModel):
    """The host supplies its authenticated SDK client and current authorization boundary."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    workflow: Text
    task_queue: Text

    def bind_client(self, client: Client, authorize: Authorize) -> "Temporal":
        try:
            common = import_module("temporalio.common")
        except ImportError:
            raise ConfigurationError("Install the temporal extra to use this workflow.") from None
        return Temporal(
            self,
            client,
            authorize,
            common.WorkflowIDReusePolicy.REJECT_DUPLICATE,
            common.WorkflowIDConflictPolicy.USE_EXISTING,
        )


class Factory:
    manifest = PluginManifest(
        name="temporal",
        version=version("eaief"),
        port="WorkflowEngine",
        capabilities=("remote_query", "remote_updates"),
        configuration_schema=Options.model_json_schema(),
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> Options:
        try:
            return Options.model_validate(dict(config))
        except ValidationError:
            raise ConfigurationError("Invalid Temporal workflow configuration.") from None


temporal = Factory()


class Temporal:
    """Map the port to acknowledged worker updates. No local lease or checkpoint capabilities."""

    def __init__(
        self,
        options: Options,
        client: Client,
        authorize: Authorize,
        reuse: object,
        conflict: object,
    ) -> None:
        self.options = options
        self.client = client
        self.authorize = authorize
        self.reuse = reuse
        self.conflict = conflict

    async def _call(
        self,
        ctx: RequestContext,
        run: Ref,
        action: str,
        key: str,
        payload: JsonValue,
        task: Ref | None = None,
    ) -> Operation:
        if (
            run.tenant != ctx.tenant
            or run.kind != "other_registered"
            or not run.id.startswith("wfr_")
            or run.revision != 1
        ):
            raise MissingRecord("Workflow unavailable.")
        if ctx.control_mode != ControlMode.AGENT_AUTONOMOUS:
            raise ConfigurationError("This client cannot enforce local stage checkpoints.")
        await self.authorize(ctx, "workflow." + action, task or run)
        address = digest([ctx.tenant, ctx.principal, run.id])
        fingerprint = digest([address, action, key, payload])
        command = {
            "run": asdict(run),
            "fingerprint": fingerprint,
            "payload": payload,
            "key": key,
            "principal": ctx.principal,
        }
        try:
            if task is not None:
                handle = await self.client.start_workflow(
                    self.options.workflow,
                    command,
                    id=address,
                    task_queue=self.options.task_queue,
                    id_reuse_policy=self.reuse,
                    id_conflict_policy=self.conflict,
                )
            else:
                handle = self.client.get_workflow_handle(address)
            # A signal and a cancellation both need the worker's decision. An
            # acknowledgement from the transport alone cannot close a human step.
            name = "eaief." + action
            if action in {"start", "query"}:
                reply = await handle.query(name, command)
            else:
                reply = await handle.execute_update(name, command, id=fingerprint)
            if not isinstance(reply, dict) or reply.get("fingerprint") != fingerprint:
                raise ValueError
            op = Operation.model_validate_json(canonical_json(reply["operation"]))
            if op.tenant != ctx.tenant or op.run != run or (task is not None and op.task != task):
                raise ValueError
            return op
        except Exception:
            # Discard SDK error details and untrusted worker responses.
            pass
        raise StorageConflict("The remote workflow did not confirm this operation.")

    async def start(self, context: RequestContext, task: Task, idempotency_key: str) -> Operation:
        if (
            task.tenant != context.tenant
            or task.created_by != context.principal
            or task.revision != 1
            or task.run is not None
            or task.state != TaskState.RECEIVED
            or not idempotency_key.strip()
        ):
            raise InvalidValue("A requester and an initial task are required.")
        run = Ref("other_registered", "wfr_" + task.id.removeprefix("tsk_"), 1, task.tenant)
        return await self._call(
            context,
            run,
            "start",
            idempotency_key,
            {"task": asdict(ref(task)), "digest": task.digest},
            ref(task),
        )

    async def query(self, context: RequestContext, run: Ref) -> Operation:
        return await self._call(context, run, "query", context.request_id, None)

    async def signal(self, context: RequestContext, run: Ref, signal: WorkflowSignal) -> None:
        await self._call(
            context, run, "signal", signal.idempotency_key, signal.model_dump(mode="json")
        )

    async def cancel(self, context: RequestContext, run: Ref, reason: str) -> Operation:
        return await self._call(context, run, "cancel", context.request_id, digest(reason))

    async def resume(self, context: RequestContext, run: Ref, lease: Lease) -> Operation:
        if lease.resource != run:
            raise StorageConflict("The lease does not address this run.")
        return await self._call(
            context, run, "resume", context.request_id, lease.model_dump(mode="json")
        )
