"""Persist public memory-fixture inputs separately from versioned registration settings."""

from collections.abc import Mapping

from eaief.kernel.canonical import digest
from eaief.kernel.errors import StorageIntegrity
from eaief.kernel.secrets import SecretReference
from eaief.model import JsonObject
from eaief.ports.source_manifest import MANIFEST_PAGE_SIZE
from eaief.ports.source_storage import SourceData

_VALUES = "memory-input-values"


async def save_settings(
    data: SourceData, source_id: str, connector: str, config: JsonObject, secrets: Mapping[str, str]
) -> JsonObject:
    for ref in secrets.values():
        SecretReference.parse(ref)
    options = config.unpack()
    records = options.get("records") if connector == "memory" else None
    if not isinstance(records, dict):
        return JsonObject({"configuration": options, "secrets": dict(secrets)})
    # The supplied mapping is the fixture's live input. A lifecycle revision needs only
    # its identity, even before the source has been activated and a snapshot exists.
    version = digest(records)
    owner = source_id + "/" + version
    if await data.get("source_settings", source_id, version) is None:
        for locator, value in records.items():
            value_ref = digest(value)
            await data.put("source_settings", _VALUES, value_ref, JsonObject({"value": value}))
            await data.put(
                "source_settings",
                owner,
                digest(locator),
                JsonObject({"locator": locator, "value_ref": value_ref}),
            )
        await data.put("source_settings", source_id, version, JsonObject({"count": len(records)}))
    del options["records"]
    return JsonObject(
        {"configuration": options, "secrets": dict(secrets), "memory_inputs": version}
    )


async def load_options(data: SourceData, source_id: str, settings: JsonObject) -> JsonObject:
    fields = settings.unpack()
    options = fields.get("configuration")
    if not isinstance(options, dict):
        raise StorageIntegrity("The source configuration is unavailable.")
    version = fields.get("memory_inputs")
    if version is None:
        return JsonObject(options)
    if not isinstance(version, str):
        raise StorageIntegrity("The memory input reference is invalid.")
    records = JsonObject({}).unpack()
    after = ""
    while True:
        rows = await data.page(
            "source_settings", source_id + "/" + version, after, MANIFEST_PAGE_SIZE
        )
        for after, row in rows.items():
            entry = row.unpack()
            locator, ref = entry.get("locator"), entry.get("value_ref")
            if not isinstance(locator, str) or not isinstance(ref, str) or digest(locator) != after:
                raise StorageIntegrity("Invalid memory input entry.")
            value = await data.get("source_settings", _VALUES, ref)
            if value is None:
                raise StorageIntegrity("A registered memory input is unavailable.")
            records[locator] = value.unpack()["value"]
        if len(rows) < MANIFEST_PAGE_SIZE:
            break
    if digest(records) != version:
        raise StorageIntegrity("Memory inputs disagree with their registered configuration.")
    options["records"] = records
    return JsonObject(options)


async def registered_value(
    data: SourceData, source_id: str, revision: int, locator: str
) -> str | None:
    """The reference of the memory input one source revision registers at a locator, if any."""
    settings = await data.get("source_settings", source_id, str(revision))
    version = settings.unpack().get("memory_inputs") if settings else None
    if not isinstance(version, str):
        return None
    entry = await data.get("source_settings", source_id + "/" + version, digest(locator))
    ref = entry.unpack().get("value_ref") if entry else None
    return ref if isinstance(ref, str) else None
