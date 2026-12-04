"""Replay ten defective observations against the unchanged synthetic acceptance cases.

Run python -m tests.retrieval.mutations DIRECTORY in a vector-enabled dev install.
Every injected value is local to a named synthetic SQLite test. Product code is untouched.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.model import IndexHit
from eaief.ports.ranking import with_fields
from tests.retrieval.examples import ref

LEXICAL = (
    "tests/contract/test_retrieval_index.py::test_lexical_noninterference_with_same_stored_inputs"
)
VECTOR = (
    "tests/contract/test_retrieval_vectors.py::test_native_exact_vector_and_fusion_noninterference"
)
BOUND = "tests/integration/test_retrieval_plans.py::test_plan_cancels_native_statement_saves_unavailable_and_releases_next_query"
RELATION = "tests/acceptance/test_retrieval_findings.py::test_relation_plan_ignores_proposals_and_returns_witnessed_authoritative_path"
SUFFIX = "[asyncio-sqlite]"
CASES = {
    "late-filter": (LEXICAL, "Excluded entries changed"),
    "fused-missing-filter": (VECTOR, "Excluded entries changed"),
    "early-count": (BOUND, "positive.returned, positive.shortfall"),
    "global-score": (LEXICAL, "Excluded entries changed"),
    "stale-standing": (
        "tests/contract/test_retrieval_index.py::test_paused_projection_checks_live_head_and_preserves_visible_sibling",
        "entries[1].revision_ref",
    ),
    "tombstone-history": (
        "tests/contract/test_retrieval_index.py::test_history_marks_standing_but_never_restores_a_withdrawal",
        "ref(w.ctx.tenant, n)",
    ),
    "unavailable-empty": (BOUND, 'negative.outcome == "unavailable"'),
    "foreign-space": (VECTOR, "DID NOT RAISE"),
    "proposal-relation": (RELATION, 'absent.outcome == "empty"'),
    "reranker-extra": (VECTOR, "DID NOT RAISE"),
}


@pytest.fixture(autouse=True)
def synthetic_mutation(request, monkeypatch):
    from eaief.ports.testing import index_kit
    from eaief.services.retrieval import GovernedIndex
    from eaief.services.retrieval.plans import Retrieval

    name = os.environ.get("EAIEF_SYNTHETIC_RANKING_MUTATION")
    if not name:
        return
    if name not in CASES or request.node.nodeid != CASES[name][0] + SUFFIX:
        pytest.fail("A mutation can run only on its designated synthetic SQLite fixture.")
    if name in {"late-filter", "fused-missing-filter", "global-score"}:
        original = index_kit.check_noninterference

        async def kit(adapter, context, cases, add_hidden):
            after_insert = False
            run_query = adapter.query

            async def insert():
                nonlocal after_insert
                await add_hidden()
                after_insert = True

            async def observed(context, query):
                hits = await run_query(context, query)
                if not after_insert or not hits:
                    return hits
                if name == "late-filter":
                    # The excluded first candidate occupied a result slot.
                    return hits[1:]
                if name == "global-score":
                    return (with_fields(hits[0], score=hits[0].score / 2), *hits[1:])
                if query.method == "fused":
                    extra = with_fields(hits[0], revision_ref=ref(context.tenant, 999))
                    return (extra, *hits[1:])
                return hits

            monkeypatch.setattr(adapter, "query", observed)
            await original(adapter, context, cases, insert)

        monkeypatch.setattr(index_kit, "check_noninterference", kit)
    elif name in {"early-count", "unavailable-empty", "proposal-relation"}:
        execute = Retrieval.execute

        def observation(row, **changes):
            fields = {key: getattr(row, key) for key in type(row).model_fields if key != "digest"}
            return type(row).model_validate(fields | changes)

        async def observed_plan(self, ctx, plan):
            rows = await execute(self, ctx, plan)
            changed = []
            for row in rows:
                if name == "early-count" and row.outcome == "found":
                    changed.append(observation(row, returned=row.returned + 1))
                elif name == "unavailable-empty" and row.outcome == "unavailable":
                    changed.append(observation(row, outcome="empty"))
                elif (
                    name == "proposal-relation" and row.outcome == "empty" and plan.expansion_depth
                ):
                    changed.append(observation(row, outcome="found"))
                else:
                    changed.append(row)
            return tuple(changed)

        monkeypatch.setattr(Retrieval, "execute", observed_plan)
    else:
        run_query = GovernedIndex.query

        async def observe_index(self, context, query):
            try:
                hits = await run_query(self, context, query)
            except InvalidValue:
                if name == "foreign-space" and query.embedder == "another@1":
                    return ()
                if name == "reranker-extra" and type(self.reranker).__name__ == "Invent":
                    return (IndexHit(revision_ref=ref(context.tenant, 999), score=0.5),)
                raise
            if name == "stale-standing" and len(hits) == 1:
                return (with_fields(hits[0], revision_ref=ref(context.tenant, 1)), *hits)
            if name == "tombstone-history" and query.history:
                return (
                    *hits,
                    with_fields(
                        hits[0], revision_ref=ref(context.tenant, 6), standing=("superseded",)
                    ),
                )
            return hits

        monkeypatch.setattr(GovernedIndex, "query", observe_index)


def run(output):
    output.mkdir(parents=True, exist_ok=False)
    nodes = sorted({test + SUFFIX for test, _ in CASES.values()})
    record = {}

    def invoke(label, selected):
        env = os.environ.copy()
        env["EAIEF_TEST_VECTOR"] = "sqlite"
        env.pop("EAIEF_SYNTHETIC_RANKING_MUTATION", None)
        if label in CASES:
            env["EAIEF_SYNTHETIC_RANKING_MUTATION"] = label
        xml = output / (label + ".xml")
        with (output / (label + ".log")).open("w", encoding="utf-8") as log:
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "--no-cov",
                    "-q",
                    "-p",
                    "tests.retrieval.mutations",
                    "--junitxml=" + str(xml),
                    *selected,
                ],
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        cases = ElementTree.parse(xml).findall(".//testcase")
        failures = [f for test in cases for f in test.findall("failure")]
        assert len(cases) == len(selected)
        assert not any(
            test.find("error") is not None or test.find("skipped") is not None for test in cases
        )
        if label in CASES:
            assert process.returncode == 1 and len(failures) == 1, label
            assert CASES[label][1] in (failures[0].text or ""), label
        else:
            assert process.returncode == 0 and not failures, label
        record[label] = {
            "nodes": selected,
            "exit": process.returncode,
            "failures": [f.get("message") for f in failures],
        }
        print(label, process.returncode, len(selected), flush=True)

    invoke("before", nodes)
    for name, (node, _) in CASES.items():
        invoke(name, [node + SUFFIX])
    invoke("after", nodes)
    (output / "outcomes.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output.resolve())
