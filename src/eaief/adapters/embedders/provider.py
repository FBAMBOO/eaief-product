"""OpenAI-compatible embeddings, with classification and a durable observation for each call."""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib.metadata import version

import anyio

from eaief.adapters.http import HTTPTimeout
from eaief.adapters.models._transport import ProviderPost
from eaief.adapters.models.accounting import PriceTable
from eaief.adapters.models.observations import CompletionReservation
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    InvalidValue,
    ObservationUnconfirmed,
    PolicyDenied,
)
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import (
    AdapterManifest,
    DirectModelInput,
    EmbeddingSegment,
    ModelInputRecord,
    ModelObservation,
)
from eaief.ports.embedding import EmbeddingResult, QueryClassification, SegmentReader
from eaief.ports.source_manifest import byte_address
from eaief.ports.storage import UnitOfWork, transaction

from .openai import decode_embeddings, embedding_request


@dataclass(frozen=True)
class _Item:
    text: str = field(repr=False)
    classification: str | None
    segment: EmbeddingSegment | None = None


class OpenAIEmbedder:
    """The raw-text port accepts query inputs. Stored inputs are supplied as ordered references."""

    def __init__(
        self,
        model: str,
        dimension: int,
        transport: ProviderPost,
        clock: Clock,
        prices: PriceTable,
        *,
        query_classification: QueryClassification | None = None,
        segments: SegmentReader | None = None,
    ) -> None:
        if not model.strip() or type(dimension) is not int or not 1 <= dimension <= 16000:
            raise ConfigurationError(
                "Configure a model identifier and supported embedding dimension."
            )
        self.model = model
        self.dimension = dimension
        self.transport = transport
        self.clock = clock
        self.prices = prices
        self.classify = query_classification
        self.segments = segments
        self.ids = IdGenerator(clock)
        self.version = version("eaief")

    async def describe(self, context: RequestContext) -> AdapterManifest:
        return AdapterManifest(
            id=self.ids.new("adp"),
            tenant=context.tenant,
            revision=1,
            created_at=self.clock.now(),
            created_by=context.principal,
            name=self.model,
            version=self.version,
            port="Embedder",
            dimension=self.dimension,
            capabilities=("embed", "classified_inputs"),
            control_modes=tuple(ControlMode),
            observable_fields=("input_digest", "vectors", "reported_model", "reported_usage"),
            limitations=("Provider internals are unobservable.", *self.transport.limitations),
        )

    async def readback(self, context: RequestContext, observation_id: str) -> ModelObservation:
        return await self.transport.read_observation(context, observation_id)

    async def embed(
        self, context: RequestContext, texts: tuple[str, ...]
    ) -> tuple[tuple[float, ...], ...]:
        """Implement the ordinary port without ever assigning an unknown text a default class."""
        items = tuple(
            _Item(text, self.classify(context, text) if self.classify else None) for text in texts
        )
        results = await self._groups(context, items)
        vectors = []
        for result in results:
            if result.vector is None:
                raise ConfigurationError("The vector method is unavailable.")
            vectors.append(result.vector)
        return tuple(vectors)

    async def embed_query(
        self,
        context: RequestContext,
        text: str,
        *,
        classification: str | None = None,
        plan: Ref | None = None,
    ) -> EmbeddingResult:
        if plan is not None and (plan.kind != "retrieval_plan" or plan.tenant != context.tenant):
            raise InvalidValue("The query plan must belong to the requesting tenant.")
        if classification is None and self.classify is not None:
            classification = self.classify(context, text)
        (result,) = await self._call(context, (_Item(text, classification),), plan)
        return result

    async def embed_segments(
        self, context: RequestContext, segments: tuple[EmbeddingSegment, ...]
    ) -> tuple[EmbeddingResult, ...]:
        if any(part.object_ref.tenant != context.tenant for part in segments):
            raise InvalidValue("Every embedding reference must belong to the requesting tenant.")
        if not segments:
            return ()
        if self.segments is None:
            raise ConfigurationError("Configure a governed input reader for stored segments.")
        async with transaction(self.transport.store, context, write=False) as unit:
            content = await self.segments(unit, context, segments)
        items = tuple(
            _Item(row.text, row.classification, part) if row is not None else None
            for part, row in zip(segments, content, strict=True)
        )
        return await self._groups(context, items)

    async def _groups(
        self, ctx: RequestContext, items: tuple[_Item | None, ...]
    ) -> tuple[EmbeddingResult, ...]:
        groups: dict[str | None, list[tuple[int, _Item]]] = defaultdict(list)
        results = [EmbeddingResult(None, None) for _ in items]
        for idx, item in enumerate(items):
            if item is not None:
                groups[item.classification].append((idx, item))
        for group in groups.values():
            values = await self._call(ctx, tuple(item for _, item in group), None)
            for (idx, _), outcome in zip(group, values, strict=True):
                results[idx] = outcome
        return tuple(results)

    async def _call(
        self, ctx: RequestContext, items: tuple[_Item, ...], plan: Ref | None
    ) -> tuple[EmbeddingResult, ...]:
        texts = tuple(i.text for i in items)
        wire = embedding_request(self.model, texts)
        refs = tuple(i.segment for i in items if i.segment is not None)
        direct = DirectModelInput(operation="embedding", segments=refs, retrieval_plan=plan)
        now = self.clock.now()
        record = ModelInputRecord(
            id=self.ids.new("inp"),
            revision=1,
            tenant=ctx.tenant,
            created_at=now,
            created_by=ctx.principal,
            observed_at=now,
            observed_input=None,
            input_digest=byte_address(wire),
            direct=direct,
            unobservable=(),
        )
        verify: Callable[[UnitOfWork], Awaitable[None]] | None = None
        if refs:
            reader = self.segments
            assert reader is not None

            async def verify_segments(unit: UnitOfWork) -> None:
                fresh = await reader(unit, ctx, refs)
                if len(fresh) != len(items) or any(
                    current is None
                    or current.classification != item.classification
                    or current.text != item.text
                    for current, item in zip(fresh, items, strict=True)
                ):
                    raise PolicyDenied("The embedding input changed before its reservation.")

            verify = verify_segments
        call = CompletionReservation(
            self.transport.store,
            self.clock,
            self.prices,
            ctx,
            self.ids.new("obs"),
            self.model,
            "openai-compatible",
            self.version,
            items[0].classification,
            record,
            ids=self.ids,
            verify_input=verify,
        )
        status = None
        failure = None
        try:
            response = await self.transport.post(ctx, call.classification, wire, reservation=call)
            status = response.status
            if not 200 <= status < 300:
                raise DeliveryFailed("The embedding provider refused the request.")
            result = decode_embeddings(response.body.decode("utf-8"), len(items), self.dimension)
            if (
                refs
                and result.model is not None
                and any(text and text in result.model for text in texts)
            ):
                raise DeliveryFailed(
                    "The embedding provider echoed its input in response metadata."
                )
        except ObservationUnconfirmed:
            raise
        except PolicyDenied:
            if (
                call.initial is None
                or call.initial.call is None
                or call.initial.call.state != "denied"
            ):
                raise
            denied = call.reference()
            return tuple(EmbeddingResult(None, denied) for _ in items)
        except anyio.get_cancelled_exc_class():
            if call.ready and not call.finishing:
                with anyio.CancelScope(shield=True):
                    await call.finish("cancelled", reason="cancelled", status=status)
            raise
        except HTTPTimeout as timeout:
            if call.ready:
                await call.finish("timed_out", reason=timeout.phase, status=status)
            failure = DeliveryFailed("The embedding request timed out.")
        except (EAIEFError, UnicodeError):
            failure = DeliveryFailed("The embedding provider did not supply a valid result.")
        if failure is not None:
            if call.ready and not call.finishing:
                await call.finish("failed", reason=failure.code, status=status)
            raise failure
        output = canonical_json([list(v) for v in result.vectors]).decode()
        await call.finish(
            "completed",
            output=output,
            reported_model=result.model,
            prompt=result.prompt_tokens,
            total=result.total_tokens,
            reason="completed",
            status=status,
            output_complete=True,
        )
        ref = call.reference(completed=True)
        return tuple(EmbeddingResult(v, ref) for v in result.vectors)
