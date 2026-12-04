# Type registry

Use `TypeRegistry(enforcement)` from `eaief.services.registry`. A `TypeKey` contains the tenant, type name and semantic version. Governance uses the tenant as the resource for schema registration and reads, and the immutable migration reference for preview and apply. The request attributes identify the selected version or object revisions.

| Operation | Permission | Result |
|---|---|---|
| `read(ctx, key)` | `type.read` | Exact schema, semantic annotations, numeric payload revision, compatibility class and reason |
| `register(ctx, key, definition)` | `admin.type.register` | Immutable definition revision and its validation notice |
| `install_builtins(ctx)` | `admin.type.register` | Materialises the 34 packaged first revisions in the tenant store, once per type |
| `register_migration(ctx, source, target, plan)` | `admin.type.migration.register` | A checked, immutable mapping reference for this version pair |
| `preview(ctx, migration, object_ref)` | `type.migration.preview` | The target typed payload for one pinned, available object |
| `dry_run(ctx, migration, object_refs)` | `type.migration.preview` | Target typed payloads in selection order |
| `apply(ctx, migration, object_refs)` | `admin.type.migration.apply` | References to the persisted object revisions, in selection order |

Preview and dry run each record one policy decision and its chained audit entry, including on denial. WP-04 publishes its usual policy notices. Type definitions, plans, objects, quarantine, cursors and domain notices stay unchanged. Preview and dry run return transformed object payload data. Grant `type.migration.preview` only to principals authorized to see those payloads. Preview and apply permissions can be granted independently. Administrative actions require an explicit administrative permit. [Policy and identity](policy.md)

Installation commits the missing definitions, their version indexes, validation records and notices in one administrative change. Repeating it preserves existing revisions. The packaged first revisions use a record of canonical schema digests checked against Draft 2020-12 at release. A mismatch refuses installation. Each tenant-submitted registration runs the full schema check.

## Names, versions and compatibility

Type names begin with a lowercase ASCII letter and can contain up to 128 lowercase letters, digits, dots, underscores and hyphens. Versions use `major.minor`, with a positive major, nonnegative minor, up to nine digits per component and no leading zeroes. Versions increase numerically. Each accepted version also takes a consecutive integer revision, which is the value stored in `TypedPayload.type_revision`. Exact earlier versions remain readable. Repeating the current registration with the same definition returns the existing revision.

The 29 historical v2 payload schemas, `eaief.source_document`, `eaief.entity`, `eaief.definition`, `eaief.equivalence` and `eaief.relation` are available to every tenant at semantic version `1.0`, payload revision 1. A fresh store can resolve them directly from the wheel. Administrators can materialise them all, and registering a successor automatically materialises its packaged predecessor. Persisted custom revisions resolve on normal repository and by-locator reads, including after restarting the service.

Definitions use JSON Schema Draft 2020-12. A different dialect is refused. The optional annotations are ordered `identity_keys` and `temporal_fields`, a `units` object mapping field names to unit names, and a `classification` of public, internal, confidential or restricted. Annotated fields must be declared in the schema. A change to these annotations is breaking. Definitions and mappings each have a canonical size limit of 65,536 bytes, 4,096 JSON nodes and 32 levels, counting their enclosing registration values.

The compatibility algorithm compares the sets of values accepted by the two schemas. It supports a single object root with `properties`, `required`, and boolean `additionalProperties` (default true). Every required field must be declared. Each property has one of the types string, integer, number, boolean or null. The optional root `$schema` selects the dialect. At the root and on properties, title, description and `$comment` have no effect on compatibility.

To decide whether a reader accepts every writer payload, every field required by the reader must be required by the writer. A closed reader requires a closed writer whose fields are all permitted by the reader. For each reader field the writer can supply, the writer's type must fit the reader's type. Integer fits number. An open writer can supply an arbitrary value for an undeclared field, so that field fails inclusion if the reader constrains it.

| Class | Earlier payloads fit the new schema | New payloads fit the earlier schema |
|---|---|---|
| Full | Yes | Yes |
| Backward | Yes | No |
| Forward | No | Yes |
| Breaking | No | No |

Run the inclusion check in both directions. A minor version must preserve readability of earlier payloads, so backward and full changes qualify. A forward-only or breaking change requires a higher major. For example, an integer field widened to number in a closed object is backward-compatible. Changing a required integer field to a required string with a different name is breaking.

Any construct outside the comparison subset, including arrays, reference keywords, enums, patterns and numeric bounds, yields a breaking classification and a recorded reason, even if two unsupported schemas look identical. A first version or a higher major can still register a valid Draft 2020-12 schema outside the subset. The complete schema is used when validating a payload. The validator resolves local references and never retrieves an external schema.

## Migration grammar

A plan contains up to 128 ordered operations. Field operands are top-level declared payload properties. They begin with an ASCII letter and contain only letters, digits and underscores, up to 128 characters. Operations and their operands are closed. Literal JSON values are data. Mapping operations have no access to provenance, ACLs, classification, the file system or Python.

| Operation | Operands | Behaviour |
|---|---|---|
| `rename` | `from`, `to` | Move a present source value to a fresh, declared destination. A collision at execution is refused. |
| `default` | `field`, `value` | Fill an absent destination field from a checked JSON literal. |
| `cast` | `field`, `to` | Preserve an identical declared type, widen integer to number, or convert an integer or boolean to its decimal or lowercase boolean string. Every input admitted by the declared source type must be convertible without loss. |
| `drop` | `field` | Remove a declared field if present. |
| `constant` | `field`, `value` | Create or replace the destination field with a checked JSON literal. |

Registration saves the validation result with its type or migration reference and publishes the catalogued validation notice in the same transaction. It checks operations in order, including the types established by earlier operations. An unsupported operation, unexpected operand or potentially lossy cast is refused before a plan is saved. Preview and apply validate the full source payload and the resulting destination payload. A value-dependent failure, such as a rename colliding with an extra field on an open input, yields an error.

### Worked example

A measurement changes from an integer count to a text count with a unit. The caller supplies a fresh authenticated request context for each distinct administrative operation. Here `request()` supplies those contexts, and `measurement` is an information-object reference at the first type revision.

```python
from eaief.model import JsonObject
from eaief.services.registry import Definition, MappingPlan, TypeKey, TypeRegistry

registry = TypeRegistry(enforcement)
old = TypeKey(tenant=tenant, name="measurement", version="1.0")
new = TypeKey(tenant=tenant, name="measurement", version="2.0")
before = Definition(
    payload_schema=JsonObject(
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["count"],
            "properties": {"count": {"type": "integer"}},
        }
    )
)
after = Definition(
    payload_schema=JsonObject(
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["reading", "unit"],
            "properties": {"reading": {"type": "string"}, "unit": {"type": "string"}},
        }
    )
)
await registry.register(request(), old, before)
await registry.register(request(), new, after)
plan = MappingPlan(
    steps=(
        JsonObject({"op": "rename", "from": "count", "to": "reading"}),
        JsonObject({"op": "cast", "field": "reading", "to": "string"}),
        JsonObject({"op": "default", "field": "unit", "value": "items"}),
    )
)
migration = await registry.register_migration(request(), old, new, plan)
preview = await registry.preview(request(), migration, measurement)
(updated,) = await registry.apply(request(), migration, (measurement,))
```

For `{"count":12}`, the preview and the persisted target payload both contain `{"reading":"12","unit":"items"}`. The object keeps its identifier, source provenance, ACL, classification and validity. Its revision increases and the outbox notice identifies the migration and the authorising decision.

An apply accepts 1–256 distinct pinned object revisions. A fenced 300-second lease serialises applies of the same migration. Each object, locator head, notice, administrative audit and completion record commit together. Retry the original selection following interruption. A completed input returns the original result reference, and a stale writer cannot publish after its lease expires. Reuse of an apply request ID with a different selection is refused. A newer source revision, deletion or quarantine can make a previously previewed input unavailable before apply.
