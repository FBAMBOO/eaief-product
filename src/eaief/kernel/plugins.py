"""Entry-point discovery for installed, trusted EAIEF adapter distributions."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import cast

from jsonschema import Draft202012Validator, SchemaError
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, JsonValue, StrictBool, ValidationError, field_validator

from .errors import InvalidPlugin

_PORTS = {
    "eaief.sources": "SourceConnector",
    "eaief.models": "ModelProvider",
    "eaief.context.ordering": "ContextOrdering",
    "eaief.context.compression": "ContextCompression",
    "eaief.embedders": "Embedder",
    "eaief.policy": "PolicyEngine",
    "eaief.tools": "Tool",
    "eaief.workflow": "WorkflowEngine",
    "eaief.verifiers": "ClaimVerifier",
    "eaief.parsers": "Parser",
    "eaief.secrets": "SecretProvider",
    "eaief.telemetry": "Telemetry",
}

PluginFactory = Callable[[Mapping[str, JsonValue]], object]


class PluginManifest(BaseModel):
    """Registration metadata with a PEP 440 version and a Draft 2020-12 configuration schema."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )
    name: str
    version: str
    port: str
    capabilities: tuple[str, ...]
    configuration_schema: dict[str, JsonValue] | StrictBool

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        try:
            Version(value)
        except InvalidVersion:
            raise ValueError("Invalid plugin version.") from None
        return value

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(values)) != len(values) or any(not value.strip() for value in values):
            raise ValueError("Capabilities require unique nonempty names.")
        return values

    @field_validator("name", "port")
    @classmethod
    def _label(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError("Expected a nonempty manifest label.")
        return value

    @field_validator("configuration_schema")
    @classmethod
    def _schema(cls, value: dict[str, JsonValue] | bool) -> dict[str, JsonValue] | bool:
        if isinstance(value, bool):
            return value
        if (
            value.get("$schema", Draft202012Validator.META_SCHEMA["$id"])
            != Draft202012Validator.META_SCHEMA["$id"]
        ):
            raise ValueError("Expected a Draft 2020-12 configuration schema.")
        try:
            Draft202012Validator.check_schema(value)
        except SchemaError:
            raise ValueError("Invalid plugin configuration schema.") from None
        return value


@dataclass(frozen=True, slots=True)
class Plugin:
    """Validated plugin metadata and a factory that the caller may instantiate."""

    manifest: PluginManifest
    factory: PluginFactory


def discover_plugins(group: str) -> dict[str, Plugin]:
    """Discover one group or raise InvalidPlugin before returning any registration."""
    port = _PORTS.get(group)
    if port is None:
        raise InvalidPlugin("Unknown EAIEF entry-point group.")
    plugins: dict[str, Plugin] = {}
    for entry in sorted(entry_points(group=group), key=lambda item: item.name):
        if entry.name in plugins:
            raise InvalidPlugin("Duplicate entry-point name in the plugin group.")
        try:
            factory: object = entry.load()
            manifest = PluginManifest.model_validate(getattr(factory, "manifest", None))
        except (ImportError, AttributeError, ValidationError):
            raise InvalidPlugin(f"Could not load a valid manifest for {entry.name!r}.") from None
        except Exception:
            # A trusted third-party module can raise its own exception during import.
            raise InvalidPlugin(f"Plugin {entry.name!r} failed during registration.") from None
        if not callable(factory) or manifest.name != entry.name or manifest.port != port:
            raise InvalidPlugin(f"Plugin {entry.name!r} does not match its registration.")
        plugins[entry.name] = Plugin(manifest, cast(PluginFactory, factory))
    return plugins
