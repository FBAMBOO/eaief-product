"""One fixed-destination HTTP attempt, shared by model and embedding operations."""

import ipaddress
import json
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import anyio

from eaief.adapters.http import HTTPPost, Limits, StreamingResponse
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    MissingRecord,
    ObservationUnconfirmed,
    PolicyDenied,
    SecretUnavailable,
)
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, SecretReference, resolve_secret
from eaief.model import JsonObject, ModelObservation, PolicyDecision
from eaief.ports.storage import ModelReservationWrite, Store, transaction

from .observations import CompletionReservation
from .retries import RetryPolicy, retry_after, retryable_status


def _contains_credential(body: bytes, secret: bytes) -> bool:
    if secret in body:
        return True
    # JSON escaping can change the wire bytes without changing a string delivered to the caller.
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        return False
    needle = secret.decode("ascii")
    parts = [value]
    while parts:
        part = parts.pop()
        if isinstance(part, str) and needle in part:
            return True
        if isinstance(part, dict):
            parts.extend(part.keys())
            parts.extend(part.values())
        elif isinstance(part, list):
            parts.extend(part)
    return False


class Egress(Protocol):
    """Return the effective policy decision after its audit commits, or raise a refusal."""

    async def enforce(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        *,
        attributes: JsonObject,
        reserve_model: ModelReservationWrite | None = None,
    ) -> PolicyDecision: ...


@dataclass(frozen=True)
class AttemptResponse:
    decision: Ref
    status: int
    body: bytes = field(repr=False)


@dataclass(frozen=True)
class StreamAttempt:
    decision: Ref
    response: StreamingResponse = field(repr=False)
    credential: bytes | None = field(repr=False)

    def checked(self, raw: str) -> None:
        if self.credential and _contains_credential(raw.encode("utf-8"), self.credential):
            raise DeliveryFailed("The provider response contained credential material.")

    def safe_prefix(self, text: str) -> int:
        """Withhold a trailing credential prefix until a later fragment resolves it."""
        if not self.credential:
            return len(text)
        secret = self.credential.decode("ascii")
        if secret in text:
            raise DeliveryFailed("The provider response contained credential material.")
        for size in range(min(len(text), len(secret) - 1), 0, -1):
            if text.endswith(secret[:size]):
                return len(text) - size
        return len(text)


class ProviderPost:
    """Transport for one authorized attempt. The caller owns the logical call and its observation."""

    def __init__(
        self,
        url: str,
        resource: Ref,
        limits: Limits,
        *,
        store: Store,
        egress: Egress | None,
        private_addresses: frozenset[str],
        allow_http: bool,
        ca_file: Path | None,
        credential: SecretReference | None,
        secrets: Mapping[str, SecretProvider],
        retries: RetryPolicy | None = None,
    ) -> None:
        try:
            address = urlsplit(url)
            host = address.hostname
            allowed = frozenset(ipaddress.ip_address(ip) for ip in private_addresses)
        except ValueError:
            raise ConfigurationError("Invalid model endpoint or private address.") from None
        if not host:
            raise ConfigurationError("Configure a fixed model endpoint.")
        trust = None
        if address.scheme == "https":
            if ca_file is None:
                raise ConfigurationError("Configure a CA bundle for the model endpoint.")
            # SSLContext by itself imports no system roots, environment CA paths or key log file.
            trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            try:
                trust.load_verify_locations(cafile=ca_file)
            except (OSError, ValueError):
                raise ConfigurationError("Cannot load the configured model CA bundle.") from None
        self._http = HTTPPost(
            url,
            frozenset({host}),
            limits,
            allow_http=allow_http,
            private_addresses=allowed,
            tls_context=trust,
        )
        self.retries = retries
        self.store = store
        self._egress = egress
        self._resource = resource
        self._credential = credential
        self._secrets = dict(secrets)

    async def _authorize(
        self,
        ctx: RequestContext,
        classification: str | None,
        *,
        reservation: CompletionReservation | None = None,
    ) -> tuple[Ref, dict[str, str], bytes | None]:
        if self._egress is None:
            raise PolicyDenied()
        # Enforcement receives the exact bound destination even for a foreign tenant or unknown class.
        attributes = JsonObject({"classification": classification})
        decision = None
        try:
            if reservation is None:
                decision = await self._egress.enforce(
                    ctx, "egress.model", self._resource, attributes=attributes
                )
            else:
                decision = await self._egress.enforce(
                    ctx,
                    "egress.model",
                    self._resource,
                    attributes=attributes,
                    reserve_model=reservation.stage,
                )
        except PolicyDenied as refusal:
            if reservation is None or await reservation.denied(refusal.decision):
                raise
        except Exception:
            pass
        if reservation is not None and decision is None:
            raise ObservationUnconfirmed(reservation.identity)
        if (
            decision is None
            or classification is None
            or decision.effect != "permit"
            or decision.obligations
            or decision.action != "egress.model"
            or decision.resource != self._resource
            or self._resource.tenant != ctx.tenant
            or decision.tenant != ctx.tenant
            or decision.principal != ctx.principal
        ):
            raise PolicyDenied()
        ref = Ref("policy_decision", decision.id, decision.revision, ctx.tenant)
        committed = None
        try:
            async with transaction(self.store, ctx, write=False) as unit:
                verified = await (await unit.repository(PolicyDecision)).get(ref)
                if reservation is None or await reservation.confirmed(unit, ref):
                    committed = verified
        except Exception:
            committed = None
        if committed is None or committed.digest != decision.digest:
            if reservation is not None:
                raise ObservationUnconfirmed(reservation.identity)
            raise PolicyDenied()
        if reservation is not None:
            reservation.ready = True
        headers = {"content-type": "application/json"}
        secret = None
        if self._credential is not None:
            try:
                resolved = await resolve_secret(self._credential, self._secrets)
                secret = resolved.get_secret_value().encode("ascii")
            except Exception:
                pass
            if not secret or any(c < 33 or c > 126 for c in secret):
                raise SecretUnavailable("The provider credential is unavailable.")
            headers["authorization"] = "Bearer " + secret.decode("ascii")
        return ref, headers, secret

    async def post(
        self,
        ctx: RequestContext,
        classification: str | None,
        body: bytes,
        *,
        reservation: CompletionReservation | None = None,
    ) -> AttemptResponse:
        try:
            async with self.stream(ctx, classification, body, reservation=reservation) as attempt:
                status = attempt.response.status
                if not 200 <= status < 300:
                    return AttemptResponse(attempt.decision, status, b"")
                raw = bytearray()
                async for _, piece in attempt.response.body:
                    raw.extend(piece)
                if attempt.credential is not None and _contains_credential(
                    bytes(raw), attempt.credential
                ):
                    raise DeliveryFailed("The provider response contained credential material.")
                return AttemptResponse(attempt.decision, status, bytes(raw))
        except (EAIEFError, TimeoutError):
            raise
        except Exception:
            pass
        raise DeliveryFailed("HTTP exchange failed.")

    @asynccontextmanager
    async def stream(
        self,
        ctx: RequestContext,
        classification: str | None,
        body: bytes,
        *,
        reservation: CompletionReservation | None,
    ) -> AsyncIterator[StreamAttempt]:
        """Retry only explicit transient statuses before handing a response to the consumer."""
        policy = self.retries
        clock = policy.monotonic if policy else anyio.current_time
        deadline = clock() + self._http.limits.total
        remaining_retries = policy.max_retries if policy else 0
        backoff = policy.initial_delay if policy else 0.0
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError
            with anyio.fail_after(remaining):
                ref, headers, secret = await self._authorize(
                    ctx, classification, reservation=reservation
                )
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError
            if reservation is not None:
                reservation.attempted = True
            async with self._http.stream(body, headers, timeout=remaining) as response:
                status = response.status
                error_body = bytearray()
                if policy and remaining_retries and status == 429:
                    async for _, piece in response.body:
                        error_body.extend(piece)
                if (
                    not policy
                    or not remaining_retries
                    or not retryable_status(status, bytes(error_body))
                ):
                    yield StreamAttempt(ref, response, secret)
                    return
                now = reservation.clock.now() if reservation else datetime.now(UTC)
                minimum = retry_after(response.headers.get("retry-after"), now)
                delay = policy.delay(backoff, minimum)
                if delay >= deadline - clock():
                    # The peer's minimum cannot fit. Return its original refusal without another POST.
                    yield StreamAttempt(ref, response, secret)
                    return
            if reservation is not None:
                reservation.retrying(status)
            remaining_retries -= 1
            backoff = min(policy.max_delay, backoff * 2)
            with anyio.fail_after(max(0.0, deadline - clock())):
                await policy.sleep(delay)

    async def read_observation(self, ctx: RequestContext, identifier: str) -> ModelObservation:
        """Return the latest locally stored revision after the ordinary classification-aware read check."""
        async with transaction(self.store, ctx, write=False) as unit:
            rows = await (await unit.repository(ModelObservation)).history(identifier)
        if not rows:
            raise MissingRecord("Model call unavailable.")
        result = rows[-1]
        if result.call is None:
            raise MissingRecord("Model call unavailable.")
        ref = Ref("model_observation", result.id, result.revision, ctx.tenant)
        if self._egress is None:
            raise PolicyDenied()
        decision = await self._egress.enforce(
            ctx,
            "observation.read",
            ref,
            attributes=JsonObject({"classification": result.call.classification}),
        )
        if (
            decision.effect != "permit"
            or decision.obligations
            or decision.resource != ref
            or decision.action != "observation.read"
            or decision.principal != ctx.principal
            or decision.tenant != ctx.tenant
        ):
            raise PolicyDenied()
        return result
