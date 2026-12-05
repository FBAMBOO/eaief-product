"""Bounded outbound HTTP/1.1 over a policy-vetted numeric destination."""

import ipaddress
import re
import socket
import ssl
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import AbstractContextManager, AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from math import isfinite
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import anyio
import h11
import idna

from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.kernel.source_errors import (
    DestinationRefused,
    InvalidDestination,
    ResponseBudgetExceeded,
    SourceRule,
)


class Post(Protocol):
    """Fixed-destination transport for an acknowledged, bounded publication."""

    async def post(self, body: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]: ...


@dataclass(frozen=True)
class Limits:
    """Seconds, byte budgets and maximum redirect hops for one logical request."""

    connect: float = 2
    total: float = 5
    response_bytes: int = 65_536
    read: float = 2
    header_bytes: int = 16_384
    expanded_bytes: int = 1_048_576
    redirects: int = 3
    first_byte: float | None = None

    def __post_init__(self) -> None:
        if (
            not all(isfinite(t) and t > 0 for t in (self.connect, self.read, self.total))
            or (
                self.first_byte is not None
                and (not isfinite(self.first_byte) or self.first_byte <= 0)
            )
            or self.connect > self.total
            or any(
                type(v) is not int or v <= 0
                for v in (self.header_bytes, self.response_bytes, self.expanded_bytes)
            )
            or type(self.redirects) is not int
            or self.redirects < 0
        ):
            raise ConfigurationError(
                "Choose positive, finite HTTP limits and a nonnegative redirect count."
            )


class HTTPTimeout(TimeoutError):
    def __init__(self, phase: str) -> None:
        self.phase = phase
        super().__init__(phase)


@dataclass(frozen=True)
class DeadlineClock:
    """A monotonic time source and a cancellation scope driven by that same clock."""

    now: Callable[[], float]
    after: Callable[[float], AbstractContextManager[object]]


ANYIO_CLOCK = DeadlineClock(anyio.current_time, anyio.fail_after)


class HTTPBudget:
    """Bound each I/O wait by its own limit and the shared monotonic call deadline."""

    def __init__(self, total: float, clock: DeadlineClock = ANYIO_CLOCK) -> None:
        self.clock = clock
        self.deadline = clock.now() + total

    @contextmanager
    def limit(self, phase: str = "total", seconds: float | None = None) -> Iterator[None]:
        start = self.clock.now()
        end = self.deadline
        if seconds is not None and start + seconds < end:
            end = start + seconds
        else:
            phase = "total"
        if end <= start:
            raise HTTPTimeout(phase)
        expired = False
        try:
            with self.clock.after(end - start):
                yield
        except HTTPTimeout:
            raise
        except TimeoutError:
            expired = True
        if expired or self.clock.now() >= end:
            raise HTTPTimeout(phase)


def _hostname(value: str) -> str:
    """Normalize the host once for authority, allow-list, DNS and TLS."""
    host = value.removesuffix(".")
    if "%" in host:
        raise ValueError
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    host = idna.encode(host, uts46=True, std3_rules=True).decode("ascii").lower()
    # Resolvers can interpret an otherwise valid DNS name as a noncanonical address.
    if all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in host.split(".")):
        raise ValueError
    return host


@dataclass(frozen=True)
class _Destination:
    host: str
    port: int
    tls: bool
    authority: bytes
    target: bytes = field(repr=False)


@dataclass(frozen=True)
class Response:
    """Response headers, raw wire payload and bounded content after HTTP content decoding."""

    status: int
    headers: Mapping[str, str] = field(repr=False)
    raw: bytes = field(repr=False)
    body: bytes = field(repr=False)
    url: str = field(repr=False)


Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[tuple[str, ...]]]


async def _resolve(host: str, port: int) -> tuple[str, ...]:
    entries = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return tuple(str(e[4][0]) for e in entries)


def _public(address: Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return _public(address.ipv4_mapped)
        if address in ipaddress.IPv6Network("64:ff9b::/96"):
            return _public(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
        # The locally assigned NAT64 prefix and transition addresses do not identify
        # a stable public endpoint from an address alone.
        if (
            address in ipaddress.IPv6Network("64:ff9b:1::/48")
            or address.sixtofour is not None
            or address.teredo is not None
        ):
            return False
    return address.is_global and not (
        address.is_multicast or address.is_reserved or address.is_link_local
    )


class HTTPClient:
    """Allow-listed GETs. Resolve and vet each hop, then dial the numeric address directly."""

    def __init__(
        self,
        allow_hosts: frozenset[str],
        limits: Limits,
        *,
        allow_http: bool = False,
        resolver: Resolver | None = None,
    ) -> None:
        self.limits = limits
        self.allow_http = allow_http
        self.resolve = resolver or _resolve
        try:
            self.hosts = frozenset(_hostname(h) for h in allow_hosts if not h.startswith("."))
            self.suffixes = tuple("." + _hostname(h[1:]) for h in allow_hosts if h.startswith("."))
        except (ValueError, UnicodeError):
            raise ConfigurationError("Invalid HTTP host allow-list.") from None

    def _destination(self, url: str) -> _Destination:
        try:
            if "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url):
                raise ValueError
            parts = urlsplit(url)
            if not parts.hostname or parts.username is not None or parts.fragment:
                raise ValueError
            host = _hostname(parts.hostname)
            if host not in self.hosts and not host.endswith(self.suffixes):
                raise InvalidDestination(SourceRule.HOST)
            tls = parts.scheme == "https"
            if not tls and not (self.allow_http and parts.scheme == "http"):
                raise InvalidDestination(SourceRule.SCHEME)
            port = parts.port if parts.port is not None else 443 if tls else 80
            if not port:
                raise ValueError
            authority = f"[{host}]" if ":" in host else host
            if parts.port is not None:
                authority += f":{port}"
            path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
            return _Destination(host, port, tls, authority.encode("ascii"), path.encode("ascii"))
        except (ValueError, UnicodeError):
            raise InvalidDestination(SourceRule.URL) from None

    async def get(self, url: str, headers: Mapping[str, str] | None = None) -> Response:
        """Fetch a source page. Recheck each redirect before carrying any request data to its origin."""
        destination = self._destination(url)
        fields = dict(headers or {})
        try:
            with anyio.fail_after(self.limits.total):
                for hop in range(self.limits.redirects + 1):
                    response = await self._exchange(url, destination, b"GET", b"", fields)
                    if response.status not in (301, 302, 303, 307, 308):
                        return response
                    if hop == self.limits.redirects or not response.headers.get("location"):
                        raise DestinationRefused(SourceRule.REDIRECT)
                    url = urljoin(url, response.headers["location"])
                    target = self._destination(url)
                    if destination.tls and not target.tls:
                        raise DestinationRefused(SourceRule.REDIRECT)
                    if (target.host, target.port, target.tls) != (
                        destination.host,
                        destination.port,
                        destination.tls,
                    ):
                        fields.clear()
                    destination = target
        except (DestinationRefused, ResponseBudgetExceeded):
            raise
        except Exception:
            raise DeliveryFailed("HTTP exchange failed.") from None
        raise DeliveryFailed("HTTP redirect limit exhausted.")

    async def _exchange(
        self,
        url: str,
        target: _Destination,
        method: bytes,
        body: bytes,
        headers: Mapping[str, str],
        *,
        private_server: bool = False,
        private_addresses: frozenset[Address] = frozenset(),
        tls_context: ssl.SSLContext | None = None,
    ) -> Response:
        async with self._request(
            url,
            target,
            method,
            body,
            headers,
            private_server=private_server,
            private_addresses=private_addresses,
            tls_context=tls_context,
        ) as (stream, protocol):
            return await self._response(stream, protocol, url)

    @asynccontextmanager
    async def _request(
        self,
        url: str,
        target: _Destination,
        method: bytes,
        body: bytes,
        headers: Mapping[str, str],
        *,
        private_server: bool = False,
        private_addresses: frozenset[Address] = frozenset(),
        tls_context: ssl.SSLContext | None = None,
        budget: HTTPBudget | None = None,
    ) -> AsyncIterator[tuple[anyio.abc.ByteStream, h11.Connection]]:
        connect_timeout = (
            budget.limit("connect", self.limits.connect)
            if budget
            else anyio.fail_after(self.limits.connect)
        )
        async with AsyncExitStack() as closing:
            with connect_timeout:
                addresses = tuple(
                    ipaddress.ip_address(a) for a in await self.resolve(target.host, target.port)
                )
                if not addresses:
                    raise DeliveryFailed("Destination unavailable.")
                if any(
                    "%" in str(a)
                    or (not private_server and a not in private_addresses and not _public(a))
                    for a in addresses
                ):
                    raise DestinationRefused(SourceRule.ADDRESS)
                stream: anyio.abc.ByteStream
                if target.tls and tls_context is not None:
                    stream = await anyio.connect_tcp(
                        str(addresses[0]),
                        target.port,
                        tls_hostname=target.host,
                        ssl_context=tls_context,
                    )
                elif target.tls:
                    stream = await anyio.connect_tcp(
                        str(addresses[0]), target.port, tls_hostname=target.host
                    )
                else:
                    stream = await anyio.connect_tcp(str(addresses[0]), target.port)
                await closing.enter_async_context(stream)
            protocol = h11.Connection(
                h11.CLIENT, max_incomplete_event_size=self.limits.header_bytes
            )
            fields = [(b"host", target.authority)]
            if method == b"POST":
                fields.append((b"content-length", str(len(body)).encode()))
            for name, value in headers.items():
                if name.lower() in {
                    "host",
                    "content-length",
                    "transfer-encoding",
                    "connection",
                    "proxy-authorization",
                }:
                    raise DeliveryFailed("Reserved HTTP request header.")
                fields.append((name.encode("ascii"), value.encode("ascii")))
            for outgoing in (
                h11.Request(method=method, target=target.target, headers=fields),
                h11.Data(data=body),
                h11.EndOfMessage(),
            ):
                data = protocol.send(outgoing)
                if data:
                    await stream.send(data)
            yield stream, protocol

    async def _receive(
        self,
        stream: anyio.abc.ByteStream,
        size: int,
        budget: HTTPBudget | None = None,
        *,
        first: bool = False,
    ) -> bytes:
        limit = (
            self.limits.first_byte
            if first and self.limits.first_byte is not None
            else self.limits.read
        )
        guard = (
            budget.limit("first_byte" if first else "between_fragments", limit)
            if budget
            else anyio.fail_after(self.limits.read)
        )
        with guard:
            try:
                return await stream.receive(size)
            except anyio.EndOfStream:
                return b""

    async def _response(
        self, stream: anyio.abc.ByteStream, protocol: h11.Connection, url: str
    ) -> Response:
        status, fields = await self._headers(stream, protocol)
        raw, decoded = bytearray(), bytearray()
        async for wire, piece in self._body(stream, protocol, status, fields):
            raw.extend(wire)
            decoded.extend(piece)
        return Response(status, fields, bytes(raw), bytes(decoded), url)

    async def _headers(
        self,
        stream: anyio.abc.ByteStream,
        protocol: h11.Connection,
        budget: HTTPBudget | None = None,
    ) -> tuple[int, dict[str, str]]:
        # h11's incomplete-event limit alone does not bound complete headers sent in one read.
        head = bytearray()
        while (end := head.find(b"\r\n\r\n")) < 0:
            if len(head) >= self.limits.header_bytes:
                raise DeliveryFailed("HTTP headers exceed the configured limit.")
            incoming = await self._receive(
                stream, min(8192, self.limits.header_bytes - len(head)), budget, first=not head
            )
            if not incoming:
                raise DeliveryFailed("Incomplete response headers.")
            head.extend(incoming)
        if end + 4 > self.limits.header_bytes:
            raise DeliveryFailed("HTTP headers exceed the configured limit.")
        protocol.receive_data(bytes(head))
        first = protocol.next_event()
        if not isinstance(first, h11.Response):
            raise DeliveryFailed("Expected a final HTTP response.")
        fields = {}
        for name, value in first.headers:
            key = name.decode("ascii")
            if key in fields and (
                key in {"location", "content-encoding", "etag", "last-modified"}
                or (budget is not None and key == "retry-after")
            ):
                raise DeliveryFailed("Ambiguous response header.")
            if budget is not None and key == "x-should-retry" and key in fields:
                # A repeated directive is ambiguous, even if its last value permits a retry.
                fields[key] = ""
            else:
                fields[key] = value.decode("latin1")
        return first.status_code, fields

    async def _body(
        self,
        stream: anyio.abc.ByteStream,
        protocol: h11.Connection,
        status: int,
        fields: Mapping[str, str],
        budget: HTTPBudget | None = None,
    ) -> AsyncIterator[tuple[bytes, bytes]]:
        # A conditional response may describe the stored representation's encoding
        # even though HTTP framing supplies no message body to decode.
        encoding = (
            "identity"
            if status in {204, 304}
            else fields.get("content-encoding", "identity").lower()
        )
        if encoding not in {"gzip", "identity"}:
            raise DeliveryFailed("Unsupported HTTP content encoding.")
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
        wire_size = expanded_size = 0
        while True:
            event = protocol.next_event()
            if event is h11.NEED_DATA:
                protocol.receive_data(await self._receive(stream, 8192, budget))
            elif isinstance(event, h11.Data):
                data = bytes(event.data)
                wire_size += len(data)
                if wire_size > self.limits.response_bytes:
                    raise ResponseBudgetExceeded(SourceRule.MAX_SNAPSHOT_BYTES)
                remaining = self.limits.expanded_bytes - expanded_size
                piece = decoder.decompress(data, remaining + 1) if decoder else data
                if len(piece) > remaining or (decoder and decoder.unconsumed_tail):
                    raise ResponseBudgetExceeded(SourceRule.MAX_SNAPSHOT_BYTES)
                if decoder and decoder.unused_data:
                    raise DeliveryFailed("Invalid or excessive compressed response.")
                expanded_size += len(piece)
                yield data, piece
            elif isinstance(event, h11.EndOfMessage):
                if event.headers or (decoder and not decoder.eof):
                    raise DeliveryFailed("Incomplete encoding or unsupported response trailers.")
                return
            else:
                raise DeliveryFailed("Incomplete response.")


@dataclass
class StreamingResponse:
    """An HTTP body scoped to the single open connection and original response bounds."""

    status: int
    headers: Mapping[str, str] = field(repr=False)
    body: AsyncIterator[tuple[bytes, bytes]] = field(repr=False)


class HTTPPost:
    """Fixed endpoint transport for webhook and OPA clients. POST is never redirected."""

    def __init__(
        self,
        url: str,
        allow_hosts: frozenset[str],
        limits: Limits,
        *,
        allow_http: bool = False,
        private_server: bool = False,
        private_addresses: frozenset[Address] = frozenset(),
        tls_context: ssl.SSLContext | None = None,
    ) -> None:
        self.client = HTTPClient(allow_hosts, limits, allow_http=allow_http)
        try:
            self.target = self.client._destination(url)
        except InvalidDestination:
            raise ConfigurationError("Choose an allowed HTTP destination.") from None
        self.url = url
        self.tls = self.target.tls
        self.private_server = private_server
        self.private_addresses = private_addresses
        self.tls_context = tls_context
        self.limits = limits

    async def post(self, body: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        """Return the first status and body or raise a redacted delivery failure."""
        try:
            with anyio.fail_after(self.limits.total):
                result = await self.client._exchange(
                    self.url,
                    self.target,
                    b"POST",
                    body,
                    headers,
                    private_server=self.private_server,
                    private_addresses=self.private_addresses,
                    tls_context=self.tls_context,
                )
                return result.status, result.body
        except Exception:
            raise DeliveryFailed("HTTP exchange failed.") from None

    @asynccontextmanager
    async def stream(
        self, body: bytes, headers: Mapping[str, str], *, budget: HTTPBudget | None = None
    ) -> AsyncIterator[StreamingResponse]:
        """Open one fixed-destination POST. The caller owns reads and the response lifetime."""
        budget = budget or HTTPBudget(self.limits.total)
        async with AsyncExitStack() as stack:
            with budget.limit():
                stream, protocol = await stack.enter_async_context(
                    self.client._request(
                        self.url,
                        self.target,
                        b"POST",
                        body,
                        headers,
                        private_server=self.private_server,
                        private_addresses=self.private_addresses,
                        tls_context=self.tls_context,
                        budget=budget,
                    )
                )
                status, fields = await self.client._headers(stream, protocol, budget)
            pieces = self.client._body(stream, protocol, status, fields, budget)

            async def bounded() -> AsyncIterator[tuple[bytes, bytes]]:
                while True:
                    with budget.limit():
                        piece = await anext(pieces, None)
                    if piece is None:
                        return
                    yield piece

            yield StreamingResponse(status, fields, bounded())
