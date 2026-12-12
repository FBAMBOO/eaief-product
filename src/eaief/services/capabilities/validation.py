"""Validate capability descriptors against a trusted Tool installation."""

from collections.abc import Mapping

from eaief.kernel.errors import InvalidPlugin, InvalidValue
from eaief.kernel.plugins import Plugin
from eaief.kernel.refs import Ref
from eaief.model import AdapterManifest, Capability, RegisterCapability
from eaief.model.payloads import check_schema


def validate_registration(
    command: RegisterCapability, manifest: AdapterManifest, installed: Mapping[str, Plugin]
) -> None:
    """Check both schemas and the exact installed adapter before publishing a revision."""
    capability = command.capability
    if capability.tenant != command.tenant or manifest.tenant != command.tenant:
        raise InvalidValue("The capability and adapter must belong to the command tenant.")
    if command.adapter != Ref("adapter", manifest.id, manifest.revision, manifest.tenant):
        raise InvalidPlugin("The capability must name the resolved adapter revision.")
    plugin = installed.get(manifest.name)
    if (
        plugin is None
        or manifest.port != "Tool"
        or plugin.manifest.port != manifest.port
        or plugin.manifest.name != manifest.name
        or plugin.manifest.version != manifest.version
    ):
        raise InvalidPlugin("The adapter revision has no matching installed Tool.")
    check_schema(capability.input_schema)
    check_schema(capability.output_schema)


def descriptions_match(registered: Capability, described: Capability) -> bool:
    """Compare the call-relevant schemas, effect class and idempotency claim without executing a tool."""
    return (
        registered.effect == described.effect
        and registered.supports_idempotency == described.supports_idempotency
        and registered.input_schema == described.input_schema
        and registered.output_schema == described.output_schema
    )
