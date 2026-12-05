"""One fixed-destination HTTP attempt, shared by model and embedding operations."""

import ipaddress
import json
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from eaief.adapters.http import (
    ANYIO_CLOCK,
    DeadlineClock,
    HTTPBudget,
    HTTPPost,
    Limits,
    StreamingResponse,
)
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    SecretUnavailable,
)
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, SecretReference, resolve_secret
from eaief.ports.storage import Store

from ._access import Egress as Egress
from ._access import JournalAccess
from .observations import CompletionReservation
from .retries import RetryPolicy, messages_retryable_status, retry_after, retryable_status


def _contains_credential(body: bytes, secret: bytes) -> bool:
    if secret in body:
        return True
    # JSON escaping can change the wire bytes without changing a string delivered to the caller.
    try:
        # Failed output may retain the original JSON. Inspect every name and value.
        value = json.loads(body, object_pairs_hook=list)
    except (ValueError, RecursionError):
        return False
    needle = secret.decode("ascii")
    parts = [value]
    while parts:
        part = parts.pop()
        if isinstance(part, str) and needle in part:
            return True
        if isinstance(part, (list, tuple)):
            parts.extend(part)
    return False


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


class ProviderPost(JournalAccess):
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
        clock: DeadlineClock = ANYIO_CLOCK,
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
        self.clock = clock
        self.limitations = (
            f"Connect timeout {limits.connect:g} s, first byte {limits.first_byte or limits.read:g} s, "
            f"between fragments {limits.read:g} s, total {limits.total:g} s.",
        )
        super().__init__(store, egress, resource)
        self._credential = credential
        self._secrets = dict(secrets)

    def budget(self) -> HTTPBudget:
        """Start a call budget using this transport's configured total timeout and clock."""
        return HTTPBudget(self._http.limits.total, self.clock)

    async def _authorize(
        self,
        ctx: RequestContext,
        classification: str | None,
        *,
        reservation: CompletionReservation | None = None,
    ) -> tuple[Ref, dict[str, str], bytes | None]:
        ref = await self.authorize(ctx, classification, reservation=reservation)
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
        messages_version: str | None = None,
        budget: HTTPBudget | None = None,
    ) -> AttemptResponse:
        try:
            async with self.stream(
                ctx,
                classification,
                body,
                reservation=reservation,
                messages_version=messages_version,
                budget=budget,
            ) as attempt:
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
        messages_version: str | None = None,
        budget: HTTPBudget | None = None,
    ) -> AsyncIterator[StreamAttempt]:
        """Retry only explicit transient statuses before handing a response to the consumer."""
        classify = messages_retryable_status if messages_version is not None else retryable_status
        policy = self.retries
        budget = budget or self.budget()
        remaining_retries = policy.max_retries if policy else 0
        backoff = policy.initial_delay if policy else 0.0
        while True:
            with budget.limit():
                ref, headers, secret = await self._authorize(
                    ctx, classification, reservation=reservation
                )
            if messages_version is not None:
                headers["anthropic-version"] = messages_version
                if secret is not None:
                    del headers["authorization"]
                    headers["x-api-key"] = secret.decode("ascii")
            if reservation is not None:
                reservation.attempted = True
            async with self._http.stream(body, headers, budget=budget) as response:
                status = response.status
                if response.headers.get("x-should-retry", "true").strip(" \t").lower() != "true":
                    yield StreamAttempt(ref, response, secret)
                    return
                error_body = bytearray()
                if policy and remaining_retries and status == 429:
                    async for _, piece in response.body:
                        error_body.extend(piece)
                if not policy or not remaining_retries or not classify(status, bytes(error_body)):
                    yield StreamAttempt(ref, response, secret)
                    return
                now = reservation.clock.now() if reservation else datetime.now(UTC)
                minimum = retry_after(response.headers.get("retry-after"), now)
                delay = policy.delay(backoff, minimum)
                if delay >= budget.deadline - self.clock.now():
                    # The peer's minimum cannot fit. Return its original refusal without another POST.
                    yield StreamAttempt(ref, response, secret)
                    return
            if reservation is not None:
                reservation.retrying(status)
            remaining_retries -= 1
            backoff = min(policy.max_delay, backoff * 2)
            with budget.limit():
                await policy.sleep(delay)
