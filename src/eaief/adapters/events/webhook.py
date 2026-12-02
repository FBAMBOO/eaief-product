"""Standard Webhooks HMAC-SHA256 event sink with two-key rotation."""

import base64
import hmac
from collections.abc import Mapping
from math import floor

import anyio

from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.kernel.secrets import SecretProvider, SecretReference, resolve_secret
from eaief.model import Event

from ..http import HTTPPost, Limits, Post
from . import check_event


class WebhookSink:
    """Sign the exact event bytes. Failed publication is retried by the WP-03 outbox."""

    def __init__(
        self,
        transport: Post,
        clock: Clock,
        references: tuple[SecretReference, ...],
        providers: Mapping[str, SecretProvider],
        limits: Limits,
    ) -> None:
        if not 1 <= len(references) <= 2 or len(set(references)) != len(references):
            raise ConfigurationError("Choose one or two distinct signing references.")
        self.transport = transport
        self.clock = clock
        self.references = references
        self.providers = providers
        self.limits = limits

    @classmethod
    def destination(
        cls,
        url: str,
        hosts: frozenset[str],
        clock: Clock,
        references: tuple[SecretReference, ...],
        providers: Mapping[str, SecretProvider],
        limits: Limits,
        *,
        allow_http: bool = False,
    ) -> "WebhookSink":
        """Build a DNS-pinned, bounded sender for an allowed public destination."""
        return cls(
            HTTPPost(url, hosts, limits, allow_http=allow_http),
            clock,
            references,
            providers,
            limits,
        )

    async def publish(self, context: RequestContext, event: Event) -> None:
        check_event(context, event)
        try:
            with anyio.fail_after(self.limits.total):
                body = canonical_json(event.model_dump(mode="json", by_alias=True))
                timestamp = str(floor(self.clock.now().timestamp()))
                material = event.id.encode() + b"." + timestamp.encode() + b"." + body
                signatures = []
                for reference in self.references:
                    value = await resolve_secret(reference, self.providers)
                    key = base64.b64decode(
                        value.get_secret_value().removeprefix("whsec_"), validate=True
                    )
                    if not key:
                        raise ValueError
                    signatures.append(
                        "v1,"
                        + base64.b64encode(hmac.digest(key, material, "sha256")).decode("ascii")
                    )
                status, _ = await self.transport.post(
                    body,
                    {
                        "content-type": "application/cloudevents+json",
                        "webhook-id": event.id,
                        "webhook-timestamp": timestamp,
                        "webhook-signature": " ".join(signatures),
                    },
                )
                if not 200 <= status < 300:
                    raise DeliveryFailed("Receiver did not acknowledge the event.")
                await anyio.lowlevel.checkpoint()
        except Exception:
            raise DeliveryFailed("Webhook delivery was not acknowledged.") from None
