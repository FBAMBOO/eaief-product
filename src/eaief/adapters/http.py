"""One bounded HTTP/1.1 exchange over an explicitly selected destination."""

import ipaddress
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Protocol
from urllib.parse import urlsplit

import anyio
import h11

from eaief.kernel.errors import ConfigurationError, DeliveryFailed


class Post(Protocol):
    """Fixed-destination transport seam for an acknowledged, bounded publication."""

    async def post(self, body: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]: ...


@dataclass(frozen=True)
class Limits:
    """Connection and overall deadlines in seconds and maximum response body size."""

    connect: float = 2
    total: float = 5
    response_bytes: int = 65536

    def __post_init__(self) -> None:
        if not (
            isfinite(self.total) and 0 < self.connect <= self.total and self.response_bytes > 0
        ):
            raise ConfigurationError("Choose positive, finite HTTP limits.")


class HTTPPost:
    """Resolve once, validate all addresses, dial a vetted IP and verify TLS for the original host."""

    def __init__(
        self,
        url: str,
        allow_hosts: frozenset[str],
        limits: Limits,
        *,
        allow_http: bool = False,
        private_server: bool = False,
    ) -> None:
        try:
            parts = urlsplit(url)
            host = parts.hostname
            if (
                not host
                or host not in allow_hosts
                or parts.username is not None
                or parts.password is not None
                or parts.fragment
                or parts.scheme not in ({"https", "http"} if allow_http else {"https"})
            ):
                raise ValueError
            self.host = host
            self.tls = parts.scheme == "https"
            self.port = parts.port or (443 if self.tls else 80)
            self.authority = parts.netloc.encode("ascii")
            self.path = (parts.path or "/").encode("ascii") + (
                b"?" + parts.query.encode("ascii") if parts.query else b""
            )
        except (ValueError, UnicodeError):
            raise ConfigurationError("Choose an allowed HTTP destination.") from None
        self.limits = limits
        self.private_server = private_server

    async def post(self, body: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        """Return one response including its status. Never follow redirects or consult proxy settings."""
        try:
            with anyio.fail_after(self.limits.total):
                with anyio.fail_after(self.limits.connect):
                    entries = await anyio.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
                    addresses = [ipaddress.ip_address(e[4][0]) for e in entries]
                    if not addresses or (
                        not self.private_server
                        and any(
                            not ip.is_global
                            or ip.is_multicast
                            or ip.is_link_local
                            or ip.is_reserved
                            for ip in addresses
                        )
                    ):
                        raise DeliveryFailed("Destination unavailable.")
                    stream: anyio.abc.ByteStream
                    if self.tls:
                        stream = await anyio.connect_tcp(
                            str(addresses[0]), self.port, tls_hostname=self.host
                        )
                    else:
                        stream = await anyio.connect_tcp(str(addresses[0]), self.port)
                async with stream:
                    protocol = h11.Connection(h11.CLIENT, max_incomplete_event_size=16384)
                    fields = [
                        (b"host", self.authority),
                        (b"content-length", str(len(body)).encode()),
                    ]
                    fields.extend(
                        (k.encode("ascii"), v.encode("ascii")) for k, v in headers.items()
                    )
                    for event in (
                        h11.Request(method=b"POST", target=self.path, headers=fields),
                        h11.Data(data=body),
                        h11.EndOfMessage(),
                    ):
                        data = protocol.send(event)
                        if data:
                            await stream.send(data)
                    result = bytearray()
                    status = 0
                    while True:
                        incoming = protocol.next_event()
                        if incoming is h11.NEED_DATA:
                            try:
                                data = await stream.receive(8192)
                            except anyio.EndOfStream:
                                data = b""
                            protocol.receive_data(data)
                        elif isinstance(incoming, h11.Response):
                            status = incoming.status_code
                        elif isinstance(incoming, h11.Data):
                            if len(result) + len(incoming.data) > self.limits.response_bytes:
                                raise DeliveryFailed("Response exceeds the configured limit.")
                            result.extend(incoming.data)
                        elif isinstance(incoming, h11.EndOfMessage):
                            return status, bytes(result)
                        elif isinstance(incoming, h11.ConnectionClosed) or incoming is h11.PAUSED:
                            raise DeliveryFailed("Incomplete response.")
        except Exception:
            raise DeliveryFailed("HTTP exchange failed.") from None
