"""One fixed-destination HTTP attempt, shared by model and embedding operations."""

import ipaddress
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from eaief.adapters.http import HTTPPost, Limits
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, DeliveryFailed, PolicyDenied, SecretUnavailable
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, SecretReference, resolve_secret
from eaief.model import JsonObject, PolicyDecision
from eaief.ports.storage import Store, transaction


class Egress(Protocol):
    """Return the effective policy decision after its audit commits, or raise a refusal."""

    async def enforce(
        self, ctx: RequestContext, action: str, resource: Ref, *, attributes: JsonObject
    ) -> PolicyDecision: ...


@dataclass(frozen=True)
class AttemptResponse:
    decision: Ref
    status: int
    body: bytes = field(repr=False)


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
        self._store = store
        self._egress = egress
        self._resource = resource
        self._credential = credential
        self._secrets = dict(secrets)

    async def post(
        self, ctx: RequestContext, classification: str | None, body: bytes
    ) -> AttemptResponse:
        if self._egress is None:
            raise PolicyDenied()
        # Enforcement receives the exact bound destination even for a foreign tenant or unknown class.
        attributes = JsonObject({"classification": classification})
        decision = None
        try:
            decision = await self._egress.enforce(
                ctx, "egress.model", self._resource, attributes=attributes
            )
        except PolicyDenied:
            raise
        except Exception:
            pass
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
            async with transaction(self._store, ctx, write=False) as unit:
                committed = await (await unit.repository(PolicyDecision)).get(ref)
        except Exception:
            pass
        if committed is None or committed.digest != decision.digest:
            raise PolicyDenied()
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
        status, raw = await self._http.post(body, headers)
        # Error bodies are unnecessary for status classification. Never forward their content.
        if not 200 <= status < 300:
            return AttemptResponse(ref, status, b"")
        if secret is not None and secret in raw:
            raise DeliveryFailed("The provider response contained credential material.")
        return AttemptResponse(ref, status, raw)
