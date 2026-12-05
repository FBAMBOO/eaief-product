"""Offline OpenAI-compatible embedding wire cases and their independent row assignments."""

import hashlib
import json
from pathlib import Path

import pytest

from eaief.adapters.embedders.openai import decode_embeddings, embedding_request
from eaief.kernel.errors import InvalidValue
from eaief.model import TokenUsage

pytestmark = [pytest.mark.unit, pytest.mark.ac("WP08-A1"), pytest.mark.case("embedding-response")]
FIXTURES = Path(__file__).resolve().parents[1] / "providers" / "exchanges"
CONSTRUCTED = json.loads((FIXTURES / "openai-embeddings.json").read_bytes())
EXPECTED = ((0.75, 0.0), (0.0, 0.5))


def decode(body):
    return decode_embeddings(json.dumps(body), len(EXPECTED), len(EXPECTED[0]))


def test_each_input_receives_its_indexed_vector_and_the_original_model_names_survive():
    fixture = CONSTRUCTED
    assert fixture["provenance"] == "constructed"
    request = fixture["request"]
    assert json.loads(embedding_request(request["model"], tuple(request["input"]))) == request
    raw = fixture["response"]
    assert tuple(tuple(row["embedding"]) for row in raw["data"]) == EXPECTED[::-1]
    delivered = decode(raw)
    assert delivered.vectors == EXPECTED
    assert delivered.model == raw["model"] != request["model"]
    assert delivered.prompt_tokens == delivered.total_tokens == TokenUsage(basis="actual", count=12)


@pytest.mark.parametrize(
    "bad_row",
    [
        {"index": 0},
        {"index": -1},
        {"index": 2},
        {"index": True},
        {"index": None},
        {"object": "unrelated"},
        {"embedding": [1.0]},
        {"embedding": [0, True]},
        {"embedding": [0, "1.0"]},
        {"embedding": [0, 1e100]},
        {"embedding": "not-a-float-vector"},
    ],
)
def test_inconsistent_embedding_rows_withhold_the_batch_then_accept_the_control(bad_row):
    raw = CONSTRUCTED["response"]
    first, second = raw["data"]
    with pytest.raises(InvalidValue):
        decode(raw | {"data": [first | bad_row, second]})
    assert decode(raw).vectors == EXPECTED


def test_reported_zero_unknown_count_and_invalid_usage_remain_distinct():
    raw = CONSTRUCTED["response"]
    absent = decode({key: value for key, value in raw.items() if key not in ("model", "usage")})
    assert absent.model is None
    assert absent.prompt_tokens == absent.total_tokens == TokenUsage(basis="unknown", count=None)
    partial = decode(raw | {"usage": {"prompt_tokens": 0}})
    assert partial.prompt_tokens == TokenUsage(basis="actual", count=0)
    assert partial.total_tokens.basis == "unknown"
    for invalid in (
        {"object": "embedding"},
        {"data": []},
        {"data": [None, None]},
        {"usage": []},
        {"model": False},
        {"model": " "},
        {"usage": {"prompt_tokens": False}},
        {"usage": {"total_tokens": -1}},
        {"usage": {"prompt_tokens": 3, "total_tokens": 2}},
    ):
        with pytest.raises(InvalidValue):
            decode(raw | invalid)
        assert decode(raw).vectors == EXPECTED


def test_replay_the_exact_recorded_local_model_response_without_a_server():
    fixture = json.loads((FIXTURES / "local-embeddings.json").read_bytes())
    assert fixture["provenance"] == "recorded"
    raw = fixture["response_body"]
    assert hashlib.sha256(raw.encode()).hexdigest() == fixture["response_sha256"]
    result = decode_embeddings(raw, 2, 384)
    expected = json.loads(raw)
    assert result.model == expected["model"] == fixture["request"]["model"]
    assert result.vectors == tuple(tuple(row["embedding"]) for row in expected["data"])
    assert result.vectors[0] != result.vectors[1]
    assert len(result.vectors[0]) == len(result.vectors[1]) == 384
    assert result.prompt_tokens == result.total_tokens == TokenUsage(basis="actual", count=24)
