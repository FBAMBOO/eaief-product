"""Framework-independent conformance skeletons, importable by adapter authors."""

import inspect
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

from eaief.kernel.errors import InvalidValue
from eaief.ports import (
    ClaimVerifier,
    Embedder,
    EventSink,
    Index,
    ModelProvider,
    Parser,
    PolicyEngine,
    Reranker,
    SecretProvider,
    SourceConnector,
    Store,
    Telemetry,
    Tokenizer,
    Tool,
    WorkflowEngine,
)

Adapter = TypeVar("Adapter")


class ConformanceKit(Generic[Adapter]):
    """Check the async surface, then run an adapter author's isolated behaviour cases."""

    def __init__(self, protocol: type[object]) -> None:
        self.protocol = protocol

    def check_surface(self, adapter: Adapter) -> None:
        """Refuse missing, synchronous or incompatible operations without invoking the adapter."""
        for name, method in inspect.getmembers(self.protocol, inspect.iscoroutinefunction):
            candidate = getattr(adapter, name, None)
            if not inspect.iscoroutinefunction(candidate):
                raise InvalidValue(f"Missing asynchronous {self.protocol.__name__}.{name}.")
            # Check both keyword and positional calls allowed by the public protocol.
            parameters = list(inspect.signature(method).parameters)[1:]
            signature = inspect.signature(candidate)
            try:
                signature.bind(*[object() for _ in parameters])
                signature.bind(**dict.fromkeys(parameters))
            except TypeError:
                raise InvalidValue(f"Incompatible signature for {name}.") from None

    async def run(self, adapter: Adapter, *cases: Callable[[Adapter], Awaitable[None]]) -> None:
        """Check the surface and run supplied cases in order, propagating the first failure."""
        self.check_surface(adapter)
        for case in cases:
            await case(adapter)


store_kit = ConformanceKit[Store](Store)
source_connector_kit = ConformanceKit[SourceConnector](SourceConnector)
parser_kit = ConformanceKit[Parser](Parser)
index_kit = ConformanceKit[Index](Index)
embedder_kit = ConformanceKit[Embedder](Embedder)
model_provider_kit = ConformanceKit[ModelProvider](ModelProvider)
reranker_kit = ConformanceKit[Reranker](Reranker)
policy_engine_kit = ConformanceKit[PolicyEngine](PolicyEngine)
tool_kit = ConformanceKit[Tool](Tool)
workflow_engine_kit = ConformanceKit[WorkflowEngine](WorkflowEngine)
claim_verifier_kit = ConformanceKit[ClaimVerifier](ClaimVerifier)
secret_provider_kit = ConformanceKit[SecretProvider](SecretProvider)
event_sink_kit = ConformanceKit[EventSink](EventSink)
telemetry_kit = ConformanceKit[Telemetry](Telemetry)
tokenizer_kit = ConformanceKit[Tokenizer](Tokenizer)
