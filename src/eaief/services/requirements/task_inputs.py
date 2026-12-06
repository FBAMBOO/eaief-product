"""Bind a task's original caller input and resolve direct proposal input by reference."""

from dataclasses import asdict

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, OriginalPrompt, RequestEnvelope, Task
from eaief.ports import SecurityUnit

from .store import reference


async def bind_prompt(
    unit: SecurityUnit, ctx: RequestContext, task: Ref, prompt: OriginalPrompt
) -> Ref:
    if (
        prompt.created_by != ctx.principal
        or prompt.tenant != ctx.tenant
        or task.tenant != ctx.tenant
    ):
        raise PolicyDenied("The original prompt must belong to its submitting caller.")
    ref = reference(prompt)
    try:
        registered = await (await unit.repository(Task)).get(task)
    except MissingRecord:
        pass  # An intake may precede the first task revision.
    else:
        envelope = await (await unit.repository(RequestEnvelope)).get(registered.request)
        if envelope.prompt != ref or envelope.principal != ctx.principal:
            raise PolicyDenied("The prompt does not belong to this task's request.")
    state = await unit.security()
    key = digest(asdict(task))
    prior = await state.get("task-original-prompt", key)
    if prior is not None and prior.unpack() != asdict(ref):
        raise StorageConflict("A task already has a different original prompt.")
    repo = await unit.repository(OriginalPrompt)
    try:
        original = await repo.get(ref)
    except MissingRecord:
        await repo.append(prompt, prompt.revision - 1)
    else:
        if original != prompt:
            raise StorageConflict("The original prompt differs from its stored revision.")
    if prior is None:
        await state.put("task-original-prompt", key, JsonObject(asdict(ref)))
    return ref


async def direct_input(
    unit: SecurityUnit, ctx: RequestContext, task: Ref, source: Ref, *, prompt: bool
) -> str:
    if task.tenant != ctx.tenant or source.tenant != ctx.tenant:
        raise PolicyDenied("Task input unavailable.")
    state = await unit.security()
    if prompt:
        binding = await state.get("task-original-prompt", digest(asdict(task)))
        if binding is None or binding.unpack() != asdict(source):
            raise InvalidValue("A direct prompt must be the stored original of this task.")
        original = await (await unit.repository(OriginalPrompt)).get(source)
        if original.created_by != ctx.principal:
            raise PolicyDenied("Task input unavailable.")
        return original.text
    from .intake import specification

    spec = await specification(unit, task)
    if source != reference(spec):
        raise InvalidValue("A direct specification must be the stored revision of this task.")
    lineage = await state.get("specification-origin", digest(asdict(source)))
    if (
        lineage is None
        or lineage.unpack().get("origin") != "caller"
        or spec.created_by != ctx.principal
    ):
        raise PolicyDenied("An unbound or model-derived specification requires a context package.")
    return canonical_json(spec.model_dump(mode="json")).decode()
