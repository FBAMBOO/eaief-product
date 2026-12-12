"""Secret reference syntax, provider port and explicit dispatch."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from pydantic import SecretStr as SecretStr

from .errors import InvalidValue, SecretUnavailable

_PROVIDER = re.compile(r"[a-z][a-z0-9-]*")
_NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")


def check_secret_name(name: str) -> None:
    """Reject empty names, nonportable path components and URI syntax."""
    if not _NAME.fullmatch(name) or name.endswith("."):
        raise InvalidValue("A secret name must be a single portable component.")


@dataclass(frozen=True, slots=True)
class SecretReference:
    """Name a provider and a single secret using the secret URI scheme."""

    provider: str
    name: str

    def __post_init__(self) -> None:
        if not _PROVIDER.fullmatch(self.provider):
            raise InvalidValue("A secret provider requires a lowercase name.")
        check_secret_name(self.name)

    @classmethod
    def parse(cls, reference: str) -> "SecretReference":
        """Parse secret://provider/name, rejecting literals and ambiguous URIs."""
        if not reference.startswith("secret://"):
            raise InvalidValue("A secret reference must use the secret URI scheme.")
        provider, _, name = reference.removeprefix("secret://").partition("/")
        return cls(provider, name)


class SecretProvider(Protocol):
    """Asynchronous port for looking up a secret without exposing it in representations."""

    async def resolve(self, name: str) -> SecretStr:
        """Resolve one name or raise SecretUnavailable."""
        ...


async def resolve_secret(
    reference: SecretReference, providers: Mapping[str, SecretProvider]
) -> SecretStr:
    """Dispatch to the named provider, failing closed for an unconfigured provider."""
    provider = providers.get(reference.provider)
    if provider is None:
        raise SecretUnavailable("The requested secret provider is not configured.")
    return await provider.resolve(reference.name)
