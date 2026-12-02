"""OPA decision API adapter. Each request carries the exact active policy input."""

import json

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.model.policy import Rule

from ..http import HTTPPost, Limits, Post
from .builtin import Attributes, BuiltinEngine, Match


class OPAEngine(BuiltinEngine):
    """Ask a configured decision endpoint for rule matches and reject ambiguous responses."""

    def __init__(self, clock: Clock, transport: Post, limits: Limits) -> None:
        super().__init__(clock)
        self.transport = transport
        self.limits = limits

    @classmethod
    def server(
        cls,
        clock: Clock,
        url: str,
        hosts: frozenset[str],
        limits: Limits,
        *,
        allow_http: bool = False,
    ) -> "OPAEngine":
        """Use a trusted, explicitly provisioned server, including a private deployment."""
        return cls(
            clock, HTTPPost(url, hosts, limits, allow_http=allow_http, private_server=True), limits
        )

    async def match(self, rules: list[Rule], attributes: Attributes, address: str) -> Match:
        failure = Match((), "OPA decision unavailable.")
        values: dict[str, JsonValue] = {
            k: list(v) if isinstance(v, list) else v for k, v in attributes.items()
        }
        payload = canonical_json(
            {
                "input": {
                    "epoch": address,
                    "attributes": values,
                    "rules": [r.model_dump(mode="json") for r in rules],
                }
            }
        )
        try:
            with anyio.fail_after(self.limits.total):
                status, body = await self.transport.post(
                    payload, {"content-type": "application/json"}
                )
            if not 200 <= status < 300 or len(body) > self.limits.response_bytes:
                return failure
            result = json.loads(body, object_pairs_hook=_unique_fields)["result"]
            if (
                not isinstance(result, dict)
                or set(result) != {"epoch", "rules"}
                or result["epoch"] != address
            ):
                return failure
            ids = result["rules"]
            if (
                not isinstance(ids, list)
                or not all(isinstance(i, str) for i in ids)
                or len(ids) != len(set(ids))
                or not set(ids) <= {r.id for r in rules}
            ):
                return failure
            return Match(tuple(ids))
        except Exception:
            return failure


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated decision field.")
    return result
