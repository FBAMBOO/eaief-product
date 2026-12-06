"""Load trusted strategy factories, verify their declarations and retain control of pins."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import PluginManifest, discover_plugins
from eaief.model import ContextItem
from eaief.model.context import ContextOmission, StrategyVersion
from eaief.ports.context_strategy import ContextCompression, ContextOrdering

ORDER = StrategyVersion(name="pins-first", version="1")
COMPRESSION = StrategyVersion(name="whole-segments", version="1")


class DefaultOrder:
    def key(self, item: ContextItem) -> tuple[str, ...]:
        return ()


class WholeSegments:
    lossless = True
    derivation: Literal["identity"] = "identity"
    maximum_chars: int | None = None

    def apply(self, text: str) -> str:
        return text


class _Factory:
    def __init__(
        self,
        port: str,
        identity: StrategyVersion,
        constructor: type[DefaultOrder] | type[WholeSegments],
    ):
        self.constructor = constructor
        self.manifest = PluginManifest(
            name=identity.name,
            version=identity.version,
            port=port,
            capabilities=("deterministic", "lossless"),
            configuration_schema={"type": "object", "additionalProperties": False},
        )

    def __call__(self, config: Mapping[str, JsonValue]) -> DefaultOrder | WholeSegments:
        if config:
            raise ConfigurationError("The built-in context strategy has no options.")
        return self.constructor()


pins_first = _Factory("ContextOrdering", ORDER, DefaultOrder)
whole_segments = _Factory("ContextCompression", COMPRESSION, WholeSegments)


@dataclass(frozen=True)
class Strategies:
    ordering: ContextOrdering
    compression: ContextCompression
    identities: tuple[StrategyVersion, StrategyVersion]

    @classmethod
    def load(cls, order: StrategyVersion, compression: StrategyVersion) -> "Strategies":
        def build(group: str, identity: StrategyVersion) -> object:
            plugin = discover_plugins(group).get(identity.name)
            if (
                plugin is None
                or plugin.manifest.version != identity.version
                or "deterministic" not in plugin.manifest.capabilities
            ):
                raise ConfigurationError(
                    "Install the configured deterministic context strategy and version."
                )
            return plugin.factory(identity.settings.unpack() if identity.settings else {})

        first = build("eaief.context.ordering", order)
        second = build("eaief.context.compression", compression)
        if not isinstance(first, ContextOrdering) or not isinstance(second, ContextCompression):
            raise ConfigurationError("The installed context strategy does not implement its port.")
        return cls(first, second, (order, compression))

    def apply(
        self, items: tuple[ContextItem, ...]
    ) -> tuple[tuple[ContextItem, ...], tuple[ContextOmission, ...]]:
        """A plugin controls neither inclusion nor the order of the mandatory groups."""

        def order(item: ContextItem) -> tuple[bool, bool, tuple[str, ...], str, int, str]:
            key = self.ordering.key(item)
            if not isinstance(key, tuple) or not all(isinstance(part, str) for part in key):
                raise InvalidValue("An ordering strategy must return a tuple of strings.")
            if self.ordering.key(item) != key:
                raise InvalidValue("The ordering strategy returned inconsistent keys.")
            return (
                not item.pinned,
                item.kind != "conflict",
                key,
                item.evidence.id,
                item.evidence.revision,
                item.locator or "",
            )

        result = []
        omitted = []
        seen: dict[tuple[object, str | None], ContextItem] = {}
        strategy = self.compression
        if strategy.lossless != (strategy.derivation == "identity") or strategy.derivation not in (
            "identity",
            "prefix",
        ):
            raise InvalidValue("The compression declaration is inconsistent.")
        for item in sorted(items, key=order):
            address = item.evidence, item.locator
            if address in seen:
                if seen[address] != item:
                    raise InvalidValue("Conflicting descriptions of the same cited segment.")
                omitted.append(
                    ContextOmission(
                        evidence=item.evidence, locator=item.locator, reason="duplicate"
                    )
                )
                continue
            seen[address] = item
            if item.pinned and not strategy.lossless:
                result.append(item)
                continue
            value = strategy.apply(item.text)
            limit = strategy.maximum_chars
            if (
                not isinstance(value, str)
                or (limit is not None and (type(limit) is not int or len(value) > limit))
                or (strategy.lossless and value != item.text)
                or (not strategy.lossless and (limit is None or value != item.text[:limit]))
            ):
                raise InvalidValue("Compression exceeded its declared bound or derivation.")
            if value != item.text:
                identity = self.identities[1]
                fields = item.model_dump(mode="json")
                fields.update(
                    text=value,
                    compression=[*item.compression, f"{identity.name}@{identity.version}:prefix"],
                )
                item = ContextItem.model_validate_json(canonical_json(fields))
            result.append(item)
        return tuple(result), tuple(omitted)
