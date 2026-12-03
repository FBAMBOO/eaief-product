"""Q02 thresholds and live, per-query observations from the frozen public-reader corpus."""

import gzip
import hashlib
import json
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest
from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import ConfigurationError
from eaief.model import SearchQuery
from tests.retrieval.q02 import CUTOFFS, frozen, measure_queries, metrics, prepare_corpus
from tests.storage.fixtures import Database, postgres_database

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("WP07-A2"), pytest.mark.case("Q02")]
ROOT = Path(__file__).resolve().parents[1] / "retrieval"
FROZEN = json.loads((ROOT / "q02-thresholds.json").read_text(encoding="utf-8"))
RAW = (ROOT / "q02-first.json.gz").read_bytes()
FIRST = json.loads(gzip.decompress(RAW).decode("utf-8"))
TOP_ONE_LOSSES = {
    "birch-delivery-direct",
    "cedar-delivery-direct",
    "elm-delivery-direct",
    "hazel-delivery-direct",
    "maple-inspection-direct",
    "oak-delivery-direct",
    "spruce-delivery-direct",
}
PG_FIVE_LOSSES = {
    "alder-inspection-direct",
    "birch-inspection-direct",
    "cedar-inspection-direct",
    "hazel-inspection-direct",
    "larch-inspection-direct",
    "spruce-inspection-direct",
    "willow-inspection-direct",
}


def test_first_complete_measurement_pins_precision_recall_counts_and_shortfall():
    assert hashlib.sha256(RAW).hexdigest() == FROZEN["raw_sha256"]
    assert FIRST["measured_commit"] == FROZEN["reference_commit"]
    data, labels = frozen("judgements")
    assert labels == FROZEN["judgements_sha256"]
    assert frozen("documents")[1] == FROZEN["documents_sha256"]
    scores, differences = metrics(FIRST["rows"], data["queries"])
    assert scores == FIRST["metrics"] and differences == FIRST["hybrid_minus_lexical"]
    lexical_differences = {}
    for k in CUTOFFS:
        value = scores[f"fused@{k}"]
        lexical = scores[f"lexical@{k}"]
        fixed = FROZEN["hybrid_thresholds"][str(k)]
        assert Fraction(value["relevant_returned"], value["requested"]) == Fraction(
            *fixed["precision_at_k"]
        )
        assert Fraction(value["relevant_returned"], value["relevant"]) == Fraction(
            *fixed["recall_at_k"]
        )
        assert (value["returned"], value["shortfall"]) == (fixed["returned"], fixed["shortfall"])
        lexical_differences[k] = (
            value["relevant_returned"] - lexical["relevant_returned"],
            value["returned"] - lexical["returned"],
            value["shortfall"] - lexical["shortfall"],
        )
    # Preserve the historical miss. The live methods below must clear both A2 comparisons.
    assert lexical_differences == {1: (-7, 2, -2), 5: (8, 10, -10), 10: (11, 20, -20)}


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(
    scope="module", params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]
)
async def q02_corpus(request, tmp_path_factory, anyio_backend):
    from tests.contract.test_retrieval_vectors import capability

    async def prepare(db):
        w, visitor, index, names, _ = await prepare_corpus(db)
        return w, visitor, index, names, await capability(db, visitor)

    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    if request.param == "postgres":
        async for db in postgres_database(request.getfixturevalue("pg_urls"), clock):
            yield await prepare(db)
    else:
        path = tmp_path_factory.mktemp("s1-retrieval") / "judged.sqlite"
        engine = database_engine(URL.create("sqlite", database=str(path)))
        try:
            await migrate(engine, "upgrade")
            yield await prepare(Database("sqlite", SQLStore(engine, clock), engine, clock))
        finally:
            await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("cutoff", CUTOFFS)
async def test_shipped_methods_meet_frozen_thresholds(q02_corpus, cutoff, request):
    w, visitor, index, names, vector = q02_corpus
    questions = frozen("judgements")[0]["queries"]
    if not vector:
        for method in ("vector", "fused"):
            query = SearchQuery(
                text=questions[0]["text"], as_of=w.database.clock.now(), method=method, limit=cutoff
            )
            with pytest.raises(ConfigurationError, match="unavailable"):
                await index.query(visitor, query)
    methods = ("lexical", "vector", "fused") if vector else ("lexical",)
    rows = await measure_queries(
        w, visitor, index, names, questions, methods=methods, cutoffs=(cutoff,)
    )
    labels = {q["id"]: set(q["relevant"]) for q in questions}
    historical = {r["id"]: r["rankings"] for r in FIRST["rows"]}
    for row in rows:
        question = row["id"]
        lexical_key = f"lexical@{cutoff}"
        assert row["rankings"][lexical_key] == historical[question][lexical_key], question
        if vector:
            fused_hits = len(labels[question].intersection(row["rankings"][f"fused@{cutoff}"]))
            lexical_hits = len(labels[question].intersection(row["rankings"][lexical_key]))
            gain = FIRST["hybrid_minus_lexical"].get(f"{question}@{cutoff}", 0)
            if cutoff == 1 and question in TOP_ONE_LOSSES:
                assert fused_hits >= lexical_hits, (question, "original first-place loss")
            if (cutoff == 5 and question in PG_FIVE_LOSSES) or gain > 0:
                assert fused_hits - lexical_hits >= max(1, gain), (
                    question,
                    cutoff,
                    "original hybrid gain",
                )
    assert len(rows) == len(labels) == len({r["id"] for r in rows}) == 122
    requested = len(rows) * cutoff
    relevant = sum(map(len, labels.values()))
    totals = {}
    for method in methods:
        key = f"{method}@{cutoff}"
        found = sum(len(labels[r["id"]].intersection(r["rankings"][key])) for r in rows)
        returned = sum(len(r["rankings"][key]) for r in rows)
        totals[method] = (
            Fraction(found, requested),
            Fraction(found, relevant),
            returned,
            requested - returned,
        )
        request.node.user_properties.append(
            (
                key,
                f"{found}/{requested}; {found}/{relevant}; {returned} returned; {requested - returned} short",
            )
        )
    if not vector:
        assert totals["lexical"][0] > 0 and totals["lexical"][2] > 0
        return
    precision, recall, returned, shortfall = totals["fused"]
    fixed = FROZEN["hybrid_thresholds"][str(cutoff)]
    assert precision >= Fraction(*fixed["precision_at_k"]) and recall >= Fraction(
        *fixed["recall_at_k"]
    )
    assert returned >= fixed["returned"] and shortfall <= fixed["shortfall"]
    lexical = totals["lexical"]
    assert precision >= lexical[0] and recall >= lexical[1], (cutoff, totals)
    assert returned >= lexical[2] and shortfall <= lexical[3], (cutoff, totals)
