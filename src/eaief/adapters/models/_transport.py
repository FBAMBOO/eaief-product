"""One fixed-destination HTTP attempt, shared by model and embedding operations."""

import ipaddress
import json
import re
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
from .validation import InvalidModelOutput, reject_json_constant

_JSON_ESCAPE = re.compile(r'\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt])')
_STREAM_ESCAPE = re.compile(_JSON_ESCAPE.pattern + r"|(?P<partial>\\(?:u[0-9a-fA-F]{0,3})?\Z)")
_ESCAPE_DEPTH = 8
_SHORT_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_WITHHELD = "The provider response could not be cleared for credential disclosure."


def _unescape(match: re.Match[str]) -> str:
    token = match[0][1:]
    return chr(int(token[1:], 16)) if token.startswith("u") else _SHORT_ESCAPES[token]


def _unsafe_text(text: str, needle: str) -> bool:
    """Inspect successive JSON string representations, including text embedded in tool arguments."""
    for _ in range(_ESCAPE_DEPTH):
        if needle in text:
            return True
        if "\\" not in text:
            return False
        text, substitutions = _JSON_ESCAPE.subn(_unescape, text)
        if not substitutions:
            return False
    # Do not retain a value whose remaining representations have not all been inspected.
    return needle in text or _JSON_ESCAPE.search(text) is not None


def _stream_prefix(text: str, needle: str, depth: int) -> int:
    """Find the earliest original character that some continuation could still complete."""
    cut = len(text)
    for size in range(min(cut, len(needle)), 0, -1):
        if text.endswith(needle[:size]):
            cut -= size
            break
    if "\\" not in text:
        return cut

    partial = ""

    def decode(match: re.Match[str]) -> str:
        nonlocal partial
        if match.lastgroup == "partial":
            partial = match[0]
            return ""
        return _unescape(match)

    # Tokenize once from the left so an already consumed backslash cannot start a second token.
    stable, count = _STREAM_ESCAPE.subn(decode, text)
    if partial:
        cut = min(cut, len(text) - len(partial))
    if not depth or not count:
        return cut

    if partial in ("\\", r"\u", r"\u0", r"\u00"):
        # Any ASCII character, including another escape introducer, can follow.
        boundary = _stream_prefix(stable, needle, depth - 1)
    elif partial:
        # An invalid continuation leaves the partial token literal. A valid one can
        # affect a match only through a credential character or JSON escape syntax.
        boundary = len(stable)
        if count > 1:
            boundary = min(boundary, _stream_prefix(stable + partial, needle, depth - 1))
        alphabet = set(needle + r"\"/bfnrtu0123456789abcdefABCDEF")
        digits = partial[2:].lower()
        for char in alphabet:
            if f"{ord(char):04x}".startswith(digits):
                boundary = min(boundary, _stream_prefix(stable + char, needle, depth - 1))
    else:
        boundary = _stream_prefix(stable, needle, depth - 1)

    if boundary >= len(stable):
        return cut
    # Each substitution consumed its source span and produced one character. Translate
    # the deeper boundary back to the caller's spelling before releasing any of it.
    for match in _JSON_ESCAPE.finditer(text):
        if match.start() >= boundary:
            break
        boundary += len(match[0]) - 1
    return min(cut, boundary)


def _contains_credential(body: bytes | str, secret: bytes) -> bool:
    """Withhold a match or a document whose strings cannot all be inspected."""
    try:
        raw = body.decode("utf-8") if isinstance(body, bytes) else body
    except UnicodeDecodeError:
        return True
    needle = secret.decode("ascii")
    if "\x00" in raw:
        return True
    if "\\" not in raw:
        # Plain UTF-8 (including a non-JSON transport response) has exactly one spelling
        # of every string. No JSON string escape can change this literal membership test.
        return needle in raw
    try:
        # Inspect every name and value even if the protocol subsequently rejects a duplicate.
        value = json.loads(raw, object_pairs_hook=list, parse_constant=reject_json_constant)
    except (ValueError, RecursionError):
        return True
    if _unsafe_text(raw, needle):
        return True
    parts = [value]
    while parts:
        part = parts.pop()
        if isinstance(part, str) and _unsafe_text(part, needle):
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

    def checked(self, raw: bytes | str) -> None:
        if self.credential and _contains_credential(raw, self.credential):
            raise DeliveryFailed(_WITHHELD)

    def checked_text(self, text: str) -> None:
        if self.credential and _unsafe_text(text, self.credential.decode("ascii")):
            raise DeliveryFailed(_WITHHELD)

    def checked_failure(self, error: EAIEFError) -> EAIEFError:
        """Validators can retain derived text, including concatenated Messages blocks."""
        if (
            isinstance(error, InvalidModelOutput)
            and self.credential
            and _unsafe_text(error.raw_output, self.credential.decode("ascii"))
        ):
            return DeliveryFailed(_WITHHELD)
        return error

    async def read_body(self) -> bytes:
        raw = bytearray()
        async for _, piece in self.response.body:
            raw.extend(piece)
        body = bytes(raw)
        self.checked(body)
        return body

    def safe_prefix(self, text: str) -> int:
        """Release only text that a subsequent fragment cannot turn into a credential."""
        if not self.credential:
            return len(text)
        self.checked_text(text)
        return _stream_prefix(text, self.credential.decode("ascii"), _ESCAPE_DEPTH)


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
                return AttemptResponse(attempt.decision, status, await attempt.read_body())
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
