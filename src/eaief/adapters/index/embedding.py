"""Local, reproducible float32 feature hashing for the reference embedder."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from math import sqrt

from eaief.kernel.canonical import digest
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.model import AdapterManifest

from .lexical import words


@dataclass(frozen=True)
class DeterministicEmbedder:
    """A configured bag of words. Each token chooses a fixed coordinate without training data."""

    name: str
    dimension: int

    def __post_init__(self) -> None:
        if (
            not self.name.strip()
            or type(self.dimension) is not int
            or not 1 <= self.dimension <= 16000
        ):
            raise ConfigurationError(
                "Choose an embedder identity and a supported vector dimension."
            )

    async def describe(self, context: RequestContext) -> AdapterManifest:
        return AdapterManifest(
            id="adp_00000000-0000-7000-8000-" + digest(self.name)[-12:],
            tenant=context.tenant,
            revision=1,
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            created_by="reference-embedder",
            name=self.name,
            version="1",
            port="Embedder",
            dimension=self.dimension,
            capabilities=("embed",),
            control_modes=tuple(ControlMode),
            observable_fields=("dimension",),
            limitations=("Token hashing can collide.",),
        )

    async def embed(
        self, context: RequestContext, texts: tuple[str, ...]
    ) -> tuple[tuple[float, ...], ...]:
        def vector(text: str) -> tuple[float, ...]:
            coordinates = [0.0] * self.dimension
            for token in words(text):
                index = (
                    int.from_bytes(sha256(token.encode("utf-8")).digest()[:8], "big")
                    % self.dimension
                )
                coordinates[index] += 1
            norm = sqrt(sum(x * x for x in coordinates)) or 1.0
            return tuple(x / norm for x in coordinates)

        return tuple(vector(text) for text in texts)
