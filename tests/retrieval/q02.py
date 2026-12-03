"""Frozen S1 measurement protocol shared by the published baseline and regression tests."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, SearchQuery
from eaief.ports import transaction
from eaief.ports.index_storage import index_data
from eaief.services.catalog.witnesses import audience
from eaief.services.registry.catalog import tenant_ref
from eaief.services.retrieval import GovernedIndex
from tests.retrieval.examples import identifier, store_documents, workshop

ROOT = Path(__file__).resolve().parents[2]
METHODS = ("lexical", "vector", "fused")
CUTOFFS = (1, 5, 10)
PROTOCOL = {"embedder": "s1-feature-hash", "dimension": 256, "rrf": 60}
EDITIONS = {"s1": "s1-retrieval", "development": "q02-development", "holdout": "q02-holdout"}


def frozen(name, edition="s1"):
    raw = (ROOT / "datasets" / EDITIONS[edition] / (name + ".json")).read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


async def prepare_corpus(database, edition="s1", *, fusion_tie=None):
    docs, digest = frozen("documents", edition)
    judgements, _ = frozen("judgements", edition)
    w = await workshop(database, 1)
    visitor_id = identifier("pri", 99)
    visitor_ref = Ref("other_registered", visitor_id, 1, w.ctx.tenant)
    declared = judgements["caller"]
    await w.identity.create_principal(
        w.request(),
        visitor_ref,
        declared["principal"],
        tuple(declared["roles"]),
        JsonObject({"clearance": declared["clearance"]}),
    )
    reader = replace(w.ctx, principal=visitor_id)
    inputs = []
    names = {}
    for number, doc in enumerate(docs, 1):
        names[identifier("obj", number)] = doc["id"]
        inputs.append(
            {
                "id": number,
                "text": doc["text"],
                "classification": doc["classification"],
                "acl": doc["acl"],
                "withheld": doc["standing"] == "withdrawn",
                "state": "superseded" if doc["standing"] == "superseded" else "raw",
            }
        )
    entries = await store_documents(w, inputs)
    index = GovernedIndex(
        w.service,
        embedder=DeterministicEmbedder(PROTOCOL["embedder"], PROTOCOL["dimension"]),
        fusion_constant=PROTOCOL["rrf"],
        **({"fusion_tie": fusion_tie} if fusion_tie is not None else {}),
    )
    await index.upsert(w.ctx, entries)
    return w, reader, index, names, digest


async def measure_queries(
    world,
    reader,
    index,
    names,
    questions,
    *,
    methods=METHODS,
    cutoffs=CUTOFFS,
    include_scores=False,
):
    """Run the shipped methods at each actual k; fusion receives the same per-method k as a caller."""
    policy = index.policy
    permit = await policy.enforce(reader, "retrieval.query", tenant_ref(reader.tenant))
    at = world.database.clock.now()
    measurements = []
    async with transaction(policy.store, reader, False) as unit:
        view = await audience(unit, reader, permit.policy_epoch)
        assert view.caller.roles == frozenset() and view.caller.attributes["clearance"] == "public"
        data = await index_data(unit)
        for row in questions:
            ranks = {}
            scores = {}
            for method in methods:
                for k in cutoffs:
                    query = SearchQuery(text=row["text"], as_of=at, limit=k, method=method)
                    hits = await index.method_hits(reader, data, view, query)
                    ids = [names[hit.revision_ref.id] for hit in hits]
                    assert len(ids) == len(set(ids)) <= k
                    ranks[f"{method}@{k}"] = ids
                    if include_scores:
                        scores[f"{method}@{k}"] = [hit.score.hex() for hit in hits]
            observation = {"id": row["id"], "rankings": ranks}
            if include_scores:
                observation["scores"] = scores
            measurements.append(observation)
    return measurements


def metrics(observations, judgements):
    """P@k uses k requested slots. Recall uses the frozen relevant labels across all queries."""
    labels = {q["id"]: set(q["relevant"]) for q in judgements}
    assert len(observations) == len(labels) == len({row["id"] for row in observations})
    assert set(labels) == {row["id"] for row in observations}
    totals = {}
    differences = {}
    for k in CUTOFFS:
        for method in METHODS:
            key = f"{method}@{k}"
            returned = sum(len(row["rankings"][key]) for row in observations)
            correct = sum(
                len(labels[row["id"]].intersection(row["rankings"][key])) for row in observations
            )
            relevant = sum(len(value) for value in labels.values())
            slots = len(observations) * k
            totals[key] = {
                "relevant_returned": correct,
                "requested": slots,
                "relevant": relevant,
                "returned": returned,
                "shortfall": slots - returned,
            }
        for row in observations:
            label = labels[row["id"]]
            fused = row["rankings"][f"fused@{k}"]
            lexical = row["rankings"][f"lexical@{k}"]
            delta = len(label.intersection(fused)) - len(label.intersection(lexical))
            if delta:
                differences[f"{row['id']}@{k}"] = delta
    return totals, differences
