"""229.35: a propagation pass killed at any point resumes to the outcome of an uninterrupted pass.

Each pass runs in its own process and engine and is killed with SIGKILL, inside a transaction or
between two. The raw record after the kill holds only what committed; delivery already refuses
everything the stop reaches. A fresh pass, with no process memory, finishes the work, and the
outcome (states, transitions, notices, effects, flags and audit entries) equals the outcome of a
pass that was never interrupted.
"""

import asyncio
import json
import sys

import anyio
import pytest
from sqlalchemy import select

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import MissingRecord
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import KnowledgeUse, Propagation
from eaief.services.knowledge.propagation import ACTION, LIVE
from eaief.services.knowledge.records import ref
from eaief.services.policy import Enforcement
from tests.integration.test_knowledge_derived import notices, revoke, states, transitions
from tests.integration.test_knowledge_ordering import RULES
from tests.integration.test_knowledge_ordering import case as case
from tests.integration.test_knowledge_use import publish
from tests.integration.test_workflow_processes import vars_from_context
from tests.workflow.active_knowledge import unreadable

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def run(w, point=None, after=0):
    """One pass in a child process with its own engine; returns its exit code and output."""
    db = w.database
    schema = None
    if db.name == "postgres":
        async with db.store.engine.connect() as connection:
            schema = (await connection.exec_driver_sql("SELECT current_schema()")).scalar_one()
    data = {
        "after": after,
        "context": vars_from_context(w.request()),
        "now": db.clock.now().isoformat(),
        "point": point,
        "schema": schema,
        "url": db.store.engine.url.render_as_string(hide_password=False),
    }
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.knowledge.propagation_worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        child.stdin.write(json.dumps(data).encode() + b"\n")
        assert await child.stdout.readline() == b"ready\n"
        with anyio.fail_after(45):
            out, _ = await child.communicate(b"go\n")
        return child.returncode, out.decode().strip()
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


def restarted(w):
    """A fresh policy engine and pass over the same store: nothing carried from the killed one."""
    clock = w.database.clock
    policy = Enforcement(w.database.store, clock, lambda: BuiltinEngine(clock))
    return Propagation(policy, (w.request(),))


async def tick(worker):
    with anyio.fail_after(45):
        return await worker.tick()


async def applied(w):
    """The pass's committed audit entries, one per transaction that changed something."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        wires = await unit.scope.db.scalars(
            select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
        )
        return [r for r in map(json.loads, wires) if r["action"] == ACTION + ".committed"]


async def outcome(w, graph):
    """What the pass left for the graph, with each item named by its role and tasks by kind."""
    roles = {item.id: name for name, item in graph.items()}

    def role(target):
        return roles.get(target.id, target.kind)

    entries = [json.dumps(r) for r in await applied(w)]
    found = {}
    for name, item in graph.items():
        async with transaction(w.database.store, w.ctx, False) as unit:
            flags = await (await knowledge_data(unit)).flagged(ref(item))
        found[name] = {
            "state": (await states(w, item))[0],
            "moves": [
                (t.previous, t.current, t.reason)
                for t in await transitions(w, item)
                if t.current not in LIVE
            ],
            "notices": [
                sorted({(role(e.target), e.operation, e.status) for e in n.effects})
                for n in await notices(w, ref(item))
            ],
            "flags": len(flags),
            "audited": sum(item.id in entry for entry in entries),
        }
    return found


async def tree(case, tag):
    """A root, a published item and a draft derived from it, and a draft derived from the first.

    Only the root and the first level are published: drafts are live too, and keep each case
    under the default per-test limit.
    """
    w = case.w
    root = await publish(case, f"{tag}-root")
    left = await publish(case, f"{tag}-left", dependencies=(ref(root),))
    right = await case.propose(f"{tag}-right", dependencies=(ref(root),))
    below = await case.propose(f"{tag}-below", dependencies=(ref(left),))
    task = w.target("task", "tsk")
    assert await KnowledgeUse(w.service, RULES).use(w.request(), task, root.scope, f"{tag}-left")
    return {"root": root, "left": left, "right": right, "below": below}


@pytest.mark.case("knowledge-propagation-kill")
@pytest.mark.parametrize(
    ("point", "after"),
    [("move", 2), ("target", 1)],
    ids=["inside-a-target", "between-targets"],
)
async def test_a_killed_notice_pass_resumes_to_the_uninterrupted_outcome(case, point, after):
    w = case.w
    use = KnowledgeUse(w.service, RULES)
    killed = await tree(case, "killed")
    await revoke(case, killed["root"])
    code, out = await run(w, point, after)
    assert code < 0 and out == "killed"
    # Raw: the first target committed with its notice's progress; the second did not.
    left, right, below = await states(w, killed["left"], killed["right"], killed["below"])
    assert sorted((left, right)) in (["active", "quarantined"], ["candidate", "quarantined"])
    assert below == "candidate"
    [notice] = await notices(w, ref(killed["root"]))
    done = {
        name: {e.status for e in notice.effects if e.target.id == killed[name].id}
        for name in ("left", "right")
    }
    assert sorted(map(sorted, done.values())) == [["done"], ["pending"]]
    # Delivered: the derived item is not served, whatever its raw state. Quarantined, it has no
    # active revision; still active, it rests on a stopped item and carries an outstanding notice.
    scope = killed["root"].scope
    if left == "quarantined":
        assert await use.use(w.request(), w.target("task", "tsk"), scope, "killed-left") is None
    else:
        with pytest.raises(MissingRecord):
            await use.use(w.request(), w.target("task", "tsk"), scope, "killed-left")
    resumed = await tick(restarted(w))
    assert resumed.quarantined == {w.ctx.tenant: 2} and not resumed.failed

    whole = await tree(case, "whole")
    await revoke(case, whole["root"])
    code, out = await run(w)
    assert code == 0 and json.loads(out) == {"quarantined": {w.ctx.tenant: 3}, "failed": {}}

    expected = await outcome(w, whole)
    assert await outcome(w, killed) == expected
    for name in ("left", "right", "below"):
        assert expected[name]["state"] == "quarantined"
        assert [current for _, current, _ in expected[name]["moves"]] == ["quarantined"]
    again = await tick(restarted(w))
    assert again.quarantined == {w.ctx.tenant: 0} and not again.failed
    assert await outcome(w, killed) == expected


async def stranded(case):
    """An active item, an item derived from it and a draft, all resting on the case's evidence."""
    w = case.w
    item = await publish(case)
    child = await publish(case, "derived", dependencies=(ref(item),))
    draft = await case.propose("draft")
    assert await KnowledgeUse(w.service, RULES).use(
        w.request(), w.target("task", "tsk"), item.scope, "inspection"
    )
    await unreadable(w, case.evidence)
    return {"item": item, "child": child, "draft": draft}


LOST = "The evidence it rests on was unreadable."
# Recorded from an uninterrupted pass over `stranded`, and checked again by its own case below:
# the footing transaction quarantines each item once, and the item's own notice then reaches the
# child, which is already stopped and is only marked done. The loss's own notice named the task at
# its commit and holds it there; the item's notice names the task for its lineage, already done.
FOOTING = {
    "item": {
        "state": "quarantined",
        "moves": [("active", "quarantined", LOST)],
        "notices": [[("child", "invalidate", "done"), ("task", "invalidate", "done")]],
        "flags": 0,
        "audited": 1,
    },
    "child": {
        "state": "quarantined",
        "moves": [("active", "quarantined", LOST)],
        "notices": [[]],
        "flags": 0,
        "audited": 2,
    },
    "draft": {
        "state": "quarantined",
        "moves": [("candidate", "quarantined", LOST)],
        "notices": [[]],
        "flags": 0,
        "audited": 1,
    },
}


@pytest.mark.case("knowledge-footing-kill")
@pytest.mark.parametrize("killed", [False, True], ids=["uninterrupted", "inside-the-footing"])
async def test_a_killed_footing_pass_resumes_to_the_uninterrupted_outcome(case, killed):
    w = case.w
    graph = await stranded(case)
    if killed:
        code, out = await run(w, "move", 2)
        assert code < 0 and out == "killed"
        # Raw: the footing transaction did not commit; nothing moved and the cursor stayed.
        assert await states(w, *graph.values()) == ["active", "active", "candidate"]
        async with transaction(w.database.store, w.ctx, False) as unit:
            data = await knowledge_data(unit)
            assert [cause for _, cause in await data.stops(0, 10)] == [case.evidence]
            assert await (await unit.security()).get("knowledge-footing-cursor", "position") is None
        # Delivered: the use is refused from the loss's own commit.
        with pytest.raises(MissingRecord, match="Support this knowledge rests on"):
            await KnowledgeUse(w.service, RULES).use(
                w.request(), w.target("task", "tsk"), graph["item"].scope, "inspection"
            )
        resumed = await tick(restarted(w))
        result = {"quarantined": resumed.quarantined, "failed": resumed.failed}
    else:
        code, out = await run(w)
        assert code == 0
        result = json.loads(out)
    assert result == {"quarantined": {w.ctx.tenant: 3}, "failed": {}}
    assert await outcome(w, graph) == FOOTING
    [loss] = await notices(w, case.evidence)
    assert [(e.target.kind, e.status) for e in loss.effects] == [("task", "pending")]
    again = await tick(restarted(w))
    assert again.quarantined == {w.ctx.tenant: 0}
    assert await outcome(w, graph) == FOOTING
