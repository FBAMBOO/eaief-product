"""OpenAI-compatible embedding request and response format."""

from dataclasses import dataclass, field

from pydantic import JsonValue

from eaief.adapters.models.validation import decode_json
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import TokenUsage
from eaief.ports.ranking import vector_bytes


@dataclass(frozen=True)
class EmbeddingResponse:
    """Ordered output from one response, with the identity and counts the provider supplied."""

    vectors: tuple[tuple[float, ...], ...] = field(repr=False)
    model: str | None
    prompt_tokens: TokenUsage
    total_tokens: TokenUsage


def embedding_request(model: str, texts: tuple[str, ...]) -> bytes:
    """Encode the configured identifier and ordered input texts for the float response format."""
    return canonical_json({"model": model, "input": list(texts), "encoding_format": "float"})


def _count(value: JsonValue) -> TokenUsage:
    if value is None:
        return TokenUsage(basis="unknown", count=None)
    if type(value) is not int or value < 0:
        raise InvalidValue("The provider supplied invalid embedding usage.")
    return TokenUsage(basis="actual", count=value)


def _coordinate(value: JsonValue) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidValue("An embedding coordinate must be numeric.")
    return float(value)


def decode_embeddings(raw: str, count: int, dimension: int) -> EmbeddingResponse:
    """Match each reported index to its input or refuse the entire inconsistent batch."""
    value = decode_json(raw)
    if not isinstance(value, dict) or value.get("object") != "list":
        raise InvalidValue("Expected an embedding list response.")
    data = value.get("data")
    if not isinstance(data, list) or len(data) != count:
        raise InvalidValue("The embedding response does not cover the requested batch.")
    rows: dict[int, tuple[float, ...]] = {}
    for row in data:
        if not isinstance(row, dict) or row.get("object") != "embedding":
            raise InvalidValue("Expected an embedding row.")
        index = row.get("index")
        if type(index) is not int or not 0 <= index < count or index in rows:
            raise InvalidValue("An embedding row has an invalid or repeated index.")
        coordinates = row.get("embedding")
        if not isinstance(coordinates, list):
            raise InvalidValue("An embedding row must contain numeric coordinates.")
        vector = tuple(_coordinate(n) for n in coordinates)
        vector_bytes(vector, dimension)
        rows[index] = vector
    reported = value.get("model")
    if reported is not None and (not isinstance(reported, str) or not reported.strip()):
        raise InvalidValue("The reported embedding model name is invalid.")
    usage = value.get("usage")
    if usage is None:
        usage = {}
    if not isinstance(usage, dict):
        raise InvalidValue("Expected an embedding usage object.")
    prompt, total = _count(usage.get("prompt_tokens")), _count(usage.get("total_tokens"))
    if prompt.count is not None and total.count is not None and total.count < prompt.count:
        raise InvalidValue("Embedding usage is inconsistent.")
    return EmbeddingResponse(tuple(rows[i] for i in range(count)), reported, prompt, total)
