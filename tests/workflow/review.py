"""Stored review evidence for short workflow trials. All readers use the real store."""

from dataclasses import asdict
from unittest.mock import patch

import pytest

from eaief.adapters.storage.coordination import RequestBindings
from eaief.adapters.storage.records import RevisionRepository
from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, PolicyDenied, StorageConflict
from eaief.model import DecideReview, IdempotencyEntry, ReviewDecision, TaskState
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.workflow import Advance
from eaief.services.requirements.store import reference
from tests.requirements.examples import revise


def fingerprint(command):
    return digest([command.created_by, command.model_dump(mode="json")])


async def historical_release(step, address):
    """Seed a task already ended by the old writer to exercise only the read path."""
    decision = await (await step.unit.repository(ReviewDecision)).get(address)
    assert decision.decision == "release"
    return Advance(
        TaskState.PARTIAL,
        outcome="released_by_review",
        outputs=((address, decision.digest),),
        delivery=decision.delivery,
        review=address,
    )


async def record_review(w, reviews, reviewer, question, command, difference):
    """Inject a single disagreement at write time and read the records back independently."""
    changed = {
        "question": {"id": w.service.ids.new("cmd"), "step": asdict(w.target(prefix="hst"))},
        "task": {"task": asdict(w.target("task", "tsk"))},
        "target": {"delivery": asdict(w.target(prefix="dlv"))},
        "target-digest": {"delivery_digest": digest(["changed digest"])},
        "other-command": {"id": w.service.ids.new("cmd")},
        "eligibility": {"created_by": w.ctx.principal},
        "adverse": {"decision": "release"},
    }.get(difference, {})
    stored = revise(command, **changed)
    fields = {
        "step": {"step": asdict(w.target(prefix="hst"))},
        "delivery": {"delivery": asdict(w.target(prefix="dlv"))},
        "digest": {"delivery_digest": digest(["different delivery"])},
        "decision": {"decision": "release"},
        "decision-deadline": {"decision": "release"},
        "historical": {"decision": "release"},
        "reverse": {"decision": "withhold"},
        "reason": {"reason": "Different reason."},
        "author": {"created_by": w.ctx.principal},
        "eligibility": {"created_by": stored.created_by},
        "other-command": {"command": asdict(reference(stored))},
        "question": {"command": asdict(reference(stored))},
        "adverse": {"decision": "release"},
        "policy": {"policy": asdict(question.eligibility)},
    }.get(difference, {})
    expected = fingerprint(stored)
    if difference == "other-command":
        expected = fingerprint(command)
    elif difference == "fingerprint":
        expected = digest(["wrong receipt fingerprint"])

    if difference == "adverse":
        with pytest.raises(PolicyDenied, match="adverse material"):
            await reviews.decide(reviewer, stored)

    append = RevisionRepository.append
    bind = RequestBindings.bind

    async def write(repo, record, expected_revision):
        if isinstance(record, DecideReview):
            if difference == "absent":
                return
            if difference in ("question", "other-command"):
                await append(repo, record, expected_revision)
            record = stored
        if isinstance(record, ReviewDecision):
            record = revise(record, **fields)
            if difference == "receipt-target":
                # Two identical decisions with different ids. Only the second is indexed.
                await append(repo, revise(record, id=extra_id), 0)
        await append(repo, record, expected_revision)

    extra_id = w.service.ids.new("rvd")

    async def index(repo, entry):
        if repo.operation == "workflow.review" and entry.key == question.id:
            if difference in ("unindexed", "receipt-lost"):
                return
            result = entry.result
            if difference == "receipt-target":
                result = type(result)(result.kind, extra_id, result.revision, result.tenant)
            entry = IdempotencyEntry(key=entry.key, fingerprint=expected, result=result)
        await bind(repo, entry)

    with (
        patch.object(RevisionRepository, "append", write),
        patch.object(RequestBindings, "bind", index),
    ):
        accepted = await reviews.decide(reviewer, command)
    assert accepted.decision == command.decision
    if difference == "policy":
        assert accepted.policy != question.eligibility
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        receipt = await (await unit.idempotency("workflow.review")).lookup(question.id)
        if difference in ("unindexed", "receipt-lost"):
            assert receipt is None
        else:
            assert receipt.fingerprint == expected
            if difference == "receipt-target":
                assert receipt.result.id == extra_id
            else:
                assert receipt.result == reference(accepted)
        saved = await (await unit.repository(ReviewDecision)).get(reference(accepted))
        assert saved == revise(accepted, **fields)
        commands = await unit.repository(DecideReview)
        if difference == "absent":
            with pytest.raises(MissingRecord):
                await commands.get(saved.command)
        else:
            assert await commands.get(saved.command) == stored
        if difference == "adverse":
            claims = await (await delivery_data(unit)).claims(saved.delivery)
            assert any(c.material and c.outcome in {"contradicted", "unsupported"} for c in claims)
            assert saved.decision == stored.decision == "release"
    return reference(accepted)


async def result_of_read(reviews, ctx, address, text):
    """Distinguish disclosure from an attempted content read and from a missing release."""
    calls = []
    read = reviews.reader.read

    async def observe(*args, **kw):
        calls.append(kw.get("raw"))
        return await read(*args, **kw)

    with patch.object(reviews.reader, "read", observe):
        try:
            view = await reviews.released(ctx, address)
        except MissingRecord:
            return "missing", len(calls)
        except StorageConflict:
            return "conflict", len(calls)
        assert view.original.raw_answer == text
        return "revealed", len(calls)
