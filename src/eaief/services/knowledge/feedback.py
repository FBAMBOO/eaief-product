"""Record untrusted feedback against a task or artefact the submitter can read now."""

from collections.abc import Awaitable, Callable, Mapping

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import Evidence, Feedback, SubmitFeedback
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.catalog.witnesses import audience, bound_witness
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .learning import late
from .records import Writer, category, execute

Reader = Callable[[RequestContext, Ref], Awaitable[object]]


def target_kind(target: Ref) -> str:
    """A task or a delivered result. No other record is a feedback target."""
    if target.kind == "task":
        return "task"
    if target.kind == "other_registered" and target.id.startswith("dlv"):
        return "delivery"
    raise InvalidValue("Feedback needs a task or a delivered result.")


def deliveries(policy: Enforcement, read: Callable[..., Awaitable[object]]) -> Reader:
    """Check a delivery through the reader that serves it, under its own task."""

    async def check(ctx: RequestContext, target: Ref) -> object:
        async with transaction(policy.store, ctx, write=False) as unit:
            row = await (await delivery_data(unit)).get(target)
        return await read(ctx, row.task, target)

    return check


class FeedbackIntake:
    """Feedback is stored, shown and reviewed. Nothing in its text is followed."""

    def __init__(self, policy: Enforcement, readers: Mapping[str, Reader]) -> None:
        self.policy = policy
        self.readers = dict(readers)

    async def submit(self, ctx: RequestContext, command: SubmitFeedback) -> Ref:
        if command.target.tenant != ctx.tenant:
            raise MissingRecord("Feedback target unavailable.")
        reader = self.readers.get(target_kind(command.target))
        if reader is None:
            raise InvalidValue("Feedback on this kind of target is not configured.")
        kind = category(command)
        try:
            await reader(ctx, command.target)
        except (MissingRecord, PolicyDenied):
            raise MissingRecord("Feedback target unavailable.") from None

        async def apply(w: Writer) -> Ref:
            view = await audience(w.unit, w.ctx, w.decision.policy_epoch)
            if len(set(command.evidence)) != len(command.evidence):
                raise InvalidValue("Duplicate feedback evidence.")
            for key in command.evidence:
                # An unknown reference is absent before it is an unindexed witness.
                await (await w.unit.repository(Evidence)).get(key)
                await bound_witness(w.unit, view, key, w.now)
            key = await w.append(
                Feedback(
                    **w.envelope("fbk"),
                    target=command.target,
                    category=kind,
                    detail=command.detail,
                    evidence=command.evidence,
                )
            )
            await (await knowledge_data(w.unit)).receive(command.target, key)
            await late(w.unit, command.target, key)
            return key

        return await execute(
            self.policy, ctx, "knowledge.feedback.submit", command.target, command, apply
        )

    async def received(self, ctx: RequestContext, target: Ref) -> tuple[Feedback, ...]:
        """For an authorised feedback reviewer. The detail is returned as stored text."""
        target_kind(target)
        if target.tenant != ctx.tenant:
            raise MissingRecord("Feedback unavailable.")
        async with Writes(self.policy).authorised(
            ctx, "knowledge.feedback.read", target, write=False
        ) as (unit, _):
            repo = await unit.repository(Feedback)
            return tuple(
                [await repo.get(key) for key in await (await knowledge_data(unit)).received(target)]
            )
