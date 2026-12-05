"""Framework-independent conformance skeletons, importable by adapter authors."""

import inspect
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import Event, IndexEntry, IndexHit, SearchQuery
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

from . import models as model_rows
from .index import IndexCase as IndexCase
from .index import check_noninterference, check_scope_and_rebuild
from .parsers import ParserExample as ParserExample
from .parsers import check_parser
from .policy import check_events, check_policy
from .sources import SourceExample as SourceExample
from .sources import check_source
from .storage import StorageExample as StorageExample
from .storage import check_blobs as check_blobs
from .storage import check_storage
from .tokenizers import TokenizerExample as TokenizerExample
from .tokenizers import check_tokenizer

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


class SourceKit(ConformanceKit[SourceConnector]):
    """Verify the source port against two independently described source states."""

    async def check_behaviour(
        self, adapter: SourceConnector, context: RequestContext, example: SourceExample
    ) -> None:
        self.check_surface(adapter)
        await check_source(adapter, context, example)


class ParserKit(ConformanceKit[Parser]):
    """Verify a parser's asynchronous contract and its observations on original source bytes."""

    async def check_behaviour(
        self, adapter: Parser, context: RequestContext, example: ParserExample
    ) -> None:
        """Check declarations, refusals and exact segments after each refusal."""
        self.check_surface(adapter)
        await check_parser(adapter, context, example)


class IndexKit(ConformanceKit[Index]):
    """Verify index behaviour with an adapter author's own disposable projection."""

    async def check_noninterference(
        self,
        adapter: Index,
        context: RequestContext,
        cases: tuple[IndexCase, ...],
        add_hidden: Callable[[], Awaitable[None]],
    ) -> None:
        """Check the port surface and compare the readable-only and mixed projections."""
        self.check_surface(adapter)
        await check_noninterference(adapter, context, cases, add_hidden)

    async def check_scope_and_rebuild(
        self,
        adapter: Index,
        caller: RequestContext,
        other: RequestContext,
        query: SearchQuery,
        replacement: IndexEntry,
    ) -> None:
        self.check_surface(adapter)
        await check_scope_and_rebuild(adapter, caller, other, query, replacement)


class EmbedderKit(ConformanceKit[Embedder]):
    async def check_behaviour(
        self, adapter: Embedder, context: RequestContext, texts: tuple[str, ...]
    ) -> None:
        from eaief.ports.ranking import embed_batch, embedding_space

        self.check_surface(adapter)
        if len(set(texts)) < 2:
            raise InvalidValue("Supply at least two independent texts.")
        _, dimension = embedding_space(await adapter.describe(context))
        together = await embed_batch(adapter, context, texts, dimension)
        for i, value in enumerate(texts):
            if (await embed_batch(adapter, context, (value,), dimension))[0] != together[i]:
                raise InvalidValue("Embedding order or repeatability differs between batches.")
        await embed_batch(adapter, context, (), dimension)


class RerankerKit(ConformanceKit[Reranker]):
    async def check_behaviour(
        self,
        adapter: Reranker,
        context: RequestContext,
        query: SearchQuery,
        hits: tuple[IndexHit, ...],
    ) -> None:
        from eaief.ports.ranking import checked_rerank

        self.check_surface(adapter)
        if len(hits) < 2:
            raise InvalidValue("Supply two permitted hits for the reranker control.")
        await checked_rerank(adapter, context, query, hits)
        await checked_rerank(adapter, context, query, ())


class ModelProviderKit(ConformanceKit[ModelProvider]):
    """Portable rows take their independent evidence from the plug-in author's fixture."""

    check_completion_confirmation = staticmethod(model_rows.check_completion_confirmation)
    check_stream_confirmation = staticmethod(model_rows.check_stream_confirmation)
    check_accounting = staticmethod(model_rows.check_accounting)
    check_egress = staticmethod(model_rows.check_egress)
    check_invalid_output = staticmethod(model_rows.check_invalid_output)
    check_cancellation = staticmethod(model_rows.check_cancellation)


class TokenizerKit(ConformanceKit[Tokenizer]):
    """Check a local estimator or an explicitly unavailable counting method."""

    async def check_behaviour(
        self, adapter: Tokenizer, context: RequestContext, example: TokenizerExample
    ) -> None:
        """Verify the async surface and run the author's independent text and budget control."""
        self.check_surface(adapter)
        await check_tokenizer(adapter, context, example)


class StoreKit(ConformanceKit[Store]):
    """Check the asynchronous surface and the built-in durable storage behavior cases."""

    async def check_behaviour(self, adapter: Store, example: StorageExample) -> None:
        """Run the portable cases on one fresh namespace shared by all transaction-local ports."""
        self.check_surface(adapter)
        await check_storage(adapter, example)


class PolicyKit(ConformanceKit[PolicyEngine]):
    """Run the same closed decision table on a fresh adapter of any implementation."""

    async def check_behaviour(
        self, adapter: PolicyEngine, context: RequestContext, resource: Ref
    ) -> None:
        self.check_surface(adapter)
        await check_policy(adapter, context, resource)


class EventKit(ConformanceKit[EventSink]):
    """Verify tenant checks, stable identity and acknowledgement by an observable sink."""

    async def check_behaviour(
        self,
        adapter: EventSink,
        context: RequestContext,
        event: Event,
        observe: Callable[[], Awaitable[tuple[str, ...]]],
    ) -> None:
        self.check_surface(adapter)
        await check_events(adapter, context, event, observe)


store_kit = StoreKit(Store)
source_connector_kit = SourceKit(SourceConnector)
parser_kit = ParserKit(Parser)
index_kit = IndexKit(Index)
embedder_kit = EmbedderKit(Embedder)
model_provider_kit = ModelProviderKit(ModelProvider)
reranker_kit = RerankerKit(Reranker)
policy_engine_kit = PolicyKit(PolicyEngine)
tool_kit = ConformanceKit[Tool](Tool)
workflow_engine_kit = ConformanceKit[WorkflowEngine](WorkflowEngine)
claim_verifier_kit = ConformanceKit[ClaimVerifier](ClaimVerifier)
secret_provider_kit = ConformanceKit[SecretProvider](SecretProvider)
event_sink_kit = EventKit(EventSink)
telemetry_kit = ConformanceKit[Telemetry](Telemetry)
tokenizer_kit = TokenizerKit(Tokenizer)
