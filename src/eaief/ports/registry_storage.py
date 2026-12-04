"""Optional grouped storage for the first version of a registry type, within its writer."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.model import Event, JsonObject, TypeDefinition, Validation


@dataclass(frozen=True, slots=True)
class TypeRegistration:
    definition: TypeDefinition
    index: JsonObject
    validation: Validation
    notice: Event


class InitialTypes(Protocol):
    async def latest(self, names: tuple[str, ...]) -> dict[str, JsonObject]: ...

    async def insert(self, registrations: tuple[TypeRegistration, ...]) -> None:
        """Insert first revisions, three indexes and first validation notices atomically."""
        ...


@runtime_checkable
class RegistryUnit(Protocol):
    async def initial_types(self) -> InitialTypes: ...
