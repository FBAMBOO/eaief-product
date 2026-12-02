"""Services supplied to a source plugin after its public configuration has been validated."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Protocol

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, SecretUnavailable
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, SecretReference, resolve_secret
from eaief.model import JsonObject, Snapshot
from eaief.ports.source_manifest import ManifestArchive


class SnapshotArchive(Protocol):
    """A source-private archive of immutable captures and the last successfully published view."""

    async def load(self, context: RequestContext, source: Ref, key: str) -> JsonObject | None: ...

    async def publish(
        self, context: RequestContext, source: Ref, snapshot: Snapshot, document: JsonObject
    ) -> None: ...


@dataclass(frozen=True)
class SourceBinding:
    """Trusted source identity, clock, snapshot storage and named secret references for one plugin."""

    source: Ref
    clock: Clock
    archive: SnapshotArchive = field(repr=False)
    references: Mapping[str, str] = field(repr=False)
    providers: Mapping[str, SecretProvider] = field(repr=False)

    manifests: ManifestArchive | None = field(default=None, repr=False)

    async def secret(self, name: str) -> str:
        """Resolve a credential only when used and redact every provider failure."""
        try:
            ref = SecretReference.parse(self.references[name])
            value = await resolve_secret(ref, self.providers)
        except Exception:
            pass
        else:
            return value.get_secret_value()
        raise SecretUnavailable("The source credential is unavailable.")


def check_locator(locator: str) -> None:
    """Require a portable, relative, slash-separated logical key."""
    if (
        not isinstance(locator, str)
        or not locator.strip()
        or "\\" in locator
        or PureWindowsPath(locator).drive
        or any(ord(c) < 32 or ord(c) == 127 for c in locator)
        or any(part in ("", ".", "..") for part in locator.split("/"))
    ):
        raise InvalidValue("The locator is outside the source scope.")


@dataclass(frozen=True)
class FeedPosition:
    """A seek position in the difference of two immutable source views."""

    before: str | None
    after: str
    last: str = ""

    def encode(self) -> str:
        return json.dumps([self.before, self.after, self.last], separators=(",", ":"))

    @classmethod
    def decode(cls, value: str) -> "FeedPosition":
        try:
            fields = json.loads(value)
            if isinstance(fields, list) and len(fields) == 3:
                before, after, last = fields
                if (
                    (before is None or isinstance(before, str))
                    and isinstance(after, str)
                    and isinstance(last, str)
                ):
                    return cls(before, after, last)
        except (ValueError, RecursionError):
            pass
        raise InvalidValue("The change cursor is invalid.")
