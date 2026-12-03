"""Q02 thresholds and live, per-query observations from the frozen public-reader corpus."""

import gzip
import hashlib
import json
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from struct import pack, unpack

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
COMPARISON = json.loads(
    gzip.decompress(
        (ROOT.parents[1] / "docs/development/wp-07-q02-comparison.json.gz").read_bytes()
    )
)
FIRST_PG = COMPARISON["postgres19"]
SELECTED = json.loads(gzip.decompress((ROOT / "q02-selected.json.gz").read_bytes()))
LOST_FIVE = ("alder", "birch", "cedar", "larch", "spruce", "willow")
KEPT_FIVE = ("hazel", "pine")
KEPT_TEN = (
    "alder",
    "birch",
    "cedar",
    "hazel",
    "larch",
    "maple",
    "oak",
    "pine",
    "rowan",
    "spruce",
    "willow",
)


def counts(rows, questions, method, k):
    labels = {q["id"]: set(q["relevant"]) for q in questions}
    return {
        r["id"]: len(labels[r["id"]].intersection(r["rankings"][f"{method}@{k}"])) for r in rows
    }


def test_first_complete_measurement_pins_precision_recall_counts_and_shortfall():
    assert hashlib.sha256(RAW).hexdigest() == FROZEN["raw_sha256"]
    data, labels = frozen("judgements")
    assert labels == FROZEN["judgements_sha256"]
    assert frozen("documents")[1] == FROZEN["documents_sha256"]
    for first, expected in ((FIRST, (89, 104, 107)), (FIRST_PG, (89, 97, 107))):
        assert first["measured_commit"] == FROZEN["reference_commit"]
        scores, differences = metrics(first["rows"], data["queries"])
        assert scores == first["metrics"] and differences == first["hybrid_minus_lexical"]
        for k, correct in zip(CUTOFFS, expected, strict=True):
            value = scores[f"fused@{k}"]
            assert value == dict(
                relevant_returned=correct,
                requested=122 * k,
                relevant=192,
                returned=122 * k,
                shortfall=0,
            )
            assert scores[f"lexical@{k}"] == dict(
                relevant_returned=96,
                requested=122 * k,
                relevant=192,
                returned=120 * k,
                shortfall=2 * k,
            )
    for k in CUTOFFS:
        shared = min(
            first["metrics"][f"fused@{k}"]["relevant_returned"] for first in (FIRST, FIRST_PG)
        )
        assert FROZEN["hybrid_thresholds"][str(k)] == dict(
            precision_at_k=[shared, 122 * k],
            recall_at_k=[shared, 192],
            returned=122 * k,
            shortfall=0,
        )
    assert SELECTED["measured_commit"] == "04ff18c600b0a34ee5823a41b89a8ac968d6d814"


def row_for(rows, name):
    return next(row["rankings"] for row in rows if row["id"] == name)


@pytest.mark.parametrize("question", sorted(TOP_ONE_LOSSES))
def test_first_place_losses_recover(question):
    assert (
        FIRST["hybrid_minus_lexical"][question + "@1"]
        == FIRST_PG["hybrid_minus_lexical"][question + "@1"]
        == -1
    )
    row = row_for(SELECTED["editions"]["s1"], question)
    assert row["fused@1"] == row["lexical@1"]


@pytest.mark.parametrize("subject", LOST_FIVE)
def test_first_and_selected_vector_rank_for_lost_top_five_gain(subject):
    question = subject + "-inspection-direct"
    card, dispatch = subject + "-inspection-card", subject + "-dispatch-card"
    for measured, ranks in (
        (FIRST["rows"], (3, 4)),
        (FIRST_PG["rows"], (4, 3)),
        (SELECTED["editions"]["s1"], (4, 3)),
    ):
        vector = row_for(measured, question)["vector@5"]
        assert (vector.index(card) + 1, vector.index(dispatch) + 1) == ranks
    scalar = COMPARISON["scalar-distance"][question]

    def bits(value):
        return unpack("<I", pack("<f", value))[0]

    assert bits(scalar[dispatch]["sqlite"]) - bits(scalar[card]["sqlite"]) == 1
    assert scalar[card]["postgres19"] == scalar[dispatch]["postgres19"]
    assert card in row_for(FIRST["rows"], question)["fused@5"]
    assert card not in row_for(SELECTED["editions"]["s1"], question)["fused@5"]


@pytest.mark.parametrize(
    ("subject", "k"), [(s, 5) for s in KEPT_FIVE] + [(s, 10) for s in KEPT_TEN]
)
def test_positive_hybrid_gain_survives(subject, k):
    question = subject + "-inspection-direct"
    assert FIRST["hybrid_minus_lexical"][f"{question}@{k}"] == 1
    data = frozen("judgements")[0]["queries"]
    rows = SELECTED["editions"]["s1"]
    assert (
        counts(rows, data, "fused", k)[question] - counts(rows, data, "lexical", k)[question] == 1
    )


@pytest.mark.parametrize("edition", ("s1", "development", "holdout"))
def test_complete_rankings_meet_acceptance(edition):
    questions = frozen("judgements", edition)[0]["queries"]
    rows = SELECTED["editions"][edition]
    totals, differences = metrics(rows, questions)
    assert len(rows) == 122 and all(value >= 0 for value in differences.values())
    for k in CUTOFFS:
        fused, lexical = (totals[f"{m}@{k}"] for m in ("fused", "lexical"))
        for denominator in ("requested", "relevant"):
            assert Fraction(fused["relevant_returned"], fused[denominator]) >= Fraction(
                lexical["relevant_returned"], lexical[denominator]
            )
        assert (
            fused["returned"] >= lexical["returned"] and fused["shortfall"] <= lexical["shortfall"]
        )
        if edition == "s1":
            fixed = FROZEN["hybrid_thresholds"][str(k)]
            assert Fraction(fused["relevant_returned"], fused["requested"]) >= Fraction(
                *fixed["precision_at_k"]
            )
            assert Fraction(fused["relevant_returned"], fused["relevant"]) >= Fraction(
                *fixed["recall_at_k"]
            )
            assert (
                fused["returned"] >= fixed["returned"] and fused["shortfall"] <= fixed["shortfall"]
            )


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(
    scope="module",
    params=[
        pytest.param(
            (store, edition),
            id=store if edition == "s1" else f"{store}-{edition}",
            marks=pytest.mark.postgres if store == "postgres" else (),
        )
        for store in ("sqlite", "postgres")
        for edition in ("s1", "development", "holdout")
    ],
)
async def q02_corpus(request, tmp_path_factory, anyio_backend):
    from tests.contract.test_retrieval_vectors import capability

    store, edition = request.param

    async def prepare(db):
        w, visitor, index, names, _ = await prepare_corpus(db, edition)
        return w, visitor, index, names, await capability(db, visitor), edition

    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    if store == "postgres":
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
@pytest.mark.parametrize(
    ("cutoff", "start"),
    [
        pytest.param(k, start, id=str(k) if start == 0 else f"{k}-from-{start}")
        for k in CUTOFFS
        for start in range(0, 122, 24)
    ],
)
async def test_shipped_methods_meet_frozen_thresholds(q02_corpus, cutoff, start, request):
    """Each native store must reproduce every ID and binary64 score in the common complete ranking."""
    w, visitor, index, names, vector, edition = q02_corpus
    questions = frozen("judgements", edition)[0]["queries"][start : start + 24]
    assert questions
    if not vector and start == 0:
        for method in ("vector", "fused"):
            query = SearchQuery(
                text=questions[0]["text"], as_of=w.database.clock.now(), method=method, limit=cutoff
            )
            with pytest.raises(ConfigurationError, match="unavailable"):
                await index.query(visitor, query)
    methods = ("lexical", "vector", "fused") if vector else ("lexical",)
    rows = await measure_queries(
        w, visitor, index, names, questions, methods=methods, cutoffs=(cutoff,), include_scores=True
    )
    expected = {row["id"]: row for row in SELECTED["editions"][edition]}
    assert [row["id"] for row in rows] == [q["id"] for q in questions]
    for row in rows:
        q = row["id"]
        for method in methods:
            key = f"{method}@{cutoff}"
            assert row["rankings"][key] == expected[q]["rankings"][key], (edition, q, key)
            assert row["scores"][key] == expected[q]["scores"][key], (edition, q, key)
        if edition == "s1":
            assert (
                row["rankings"][f"lexical@{cutoff}"]
                == row_for(FIRST["rows"], q)[f"lexical@{cutoff}"]
            )
    for method in methods:
        found = sum(counts(rows, questions, method, cutoff).values())
        returned = sum(len(r["rankings"][f"{method}@{cutoff}"]) for r in rows)
        request.node.user_properties.append(
            (
                f"{method}@{cutoff}",
                f"{found} relevant, {returned} returned, {len(rows) * cutoff - returned} short",
            )
        )
    if vector:
        lexical = counts(rows, questions, "lexical", cutoff)
        for q, found in counts(rows, questions, "fused", cutoff).items():
            assert found >= lexical[q], (edition, q, cutoff)
