# Domain contracts and adapter ports

The public Python models are exported from `eaief.model`. A revision is an immutable record. Embedded values such as a context item or an authority scope obtain their identity from the enclosing revision. The schema bundle gives field names, types, identifier prefixes and enumeration values. The migration table also names the disposition of each older operation. [JSON Schema bundle](../../contracts/v3/eaief.v3.schema.json) · [MAPPING.md](../../contracts/v3/MAPPING.md)

## Creating and reading revisions

Supply a tenant, positive revision, UTC-aware creation time, creator and prefixed UUIDv7. The kernel can generate identifiers using an injected clock. In Python constructors use native dates, enumerations, kernel references and tuples. On the wire, use RFC 3339 dates, enumeration strings, reference objects and arrays. `model_validate_json` rejects invalid records with a kernel problem code. `model_dump_json` produces the wire record, including its digest.

```python
from datetime import UTC, datetime

from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator
from eaief.model import OriginalPrompt

clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
ids = IdGenerator(clock)
prompt = OriginalPrompt(
    id=ids.new(OriginalPrompt.prefix),
    tenant="workshop",
    revision=1,
    created_at=clock.now(),
    created_by="curator",
    text="Which observations support this conclusion?",
)
assert OriginalPrompt.model_validate_json(prompt.model_dump_json()) == prompt
```

The digest is the kernel's SHA-256 of RFC 8785 canonical JSON, rendered as `sha256:<lowercase hex>`. It covers **all domain fields with their defaults expanded**. The six excluded envelope fields are `id`, `tenant`, `revision`, `created_at`, `created_by` and `digest`. References inside the content retain their tenant, ID, kind and revision. An embedded revision contributes its complete wire record, including its own evidence of identity and integrity. An observation time, action idempotency key, event subject or approval binding inside the content participates. Two records can therefore have the same content digest and different revision identities. Use a full revision reference to bind identity. A supplied digest is checked during construction. Key order, JSON escapes, equivalent JSON number encodings and equivalent UTC offsets preserve the digest. RFC 8785 distinguishes different Unicode code point sequences.

To create a successor, construct a new validated record using the new revision number, authorship and content. A copy with field updates raises `invalid-value`. Collections are tuples and `JsonObject.unpack()` returns a fresh JSON tree. Pydantic's low-level trusted construction bypasses validation and is unsuitable for wire input.

| Concept | Python types |
|---|---|
| Source registration and change tracking | `Source`, `SourceCapabilities`, `Snapshot`, `ChangeCursor`, `Tombstone`, `AuthorityScope` |
| Information and provenance | `InformationObject`, `TypeDefinition`, `Relation`, `Evidence`, `Conflict`, `Provenance`, `Validity` |
| Intake and task status | `OriginalPrompt`, `RequestEnvelope`, `TaskSpecification`, `Task`, `TaskState`, `Operation` |
| Evidence requirements | `RequirementProfile`, `Requirement`, `Gap`, `SufficiencyReport` |
| Retrieval and context | `RetrievalPlan`, `RetrievalResult`, `ContextPackage`, `ContextItem`, `ContextDiff`, `ModelInputRecord` |
| Reasoning and delivery | `Claim`, `ClaimAssessment`, `ReasoningCertificate`, `Validation`, `Delivery` |
| Capabilities and action | `Capability`, `Plan`, `PlanStep`, `ActionIntent`, `PolicyDecision`, `ApprovalRequest`, `Approval`, `Execution`, `Receipt` |
| Knowledge | `KnowledgeItem`, `KnowledgeTransition`, `Feedback`, `InvalidationNotice`, `Hold` |
| Collaboration | `Handoff`, `AdapterManifest`, `ModelObservation` |
| Governance | `AuditRecord`, `Event`, `Budget`, `Reservation`, `Tenant`, `Principal` |

Information objects and claims carry independent epistemic and lifecycle statuses. Evidence records name the subjects, predicate, conclusion, authority, record status and temporal bounds. `Delivery` preserves the raw answer, delivered answer and disposition. A released answer equals the original. Withholding and escalation preserve the raw answer with a null delivered answer. The verification service evaluates evidence in WP-11.

## Payload schemas

An information object embeds a `TypedPayload` with `type_id`, `type_revision` and an immutable `content` object. Built-in revision 1 schemas are installed as package data. For a custom type, create a `TypeDefinition` with its tenant, revision, type ID and Draft 2020-12 `payload_schema`. Pass the same registry when loading the resulting record.

```python
from eaief.model import InformationObject, PayloadRegistry


def read_information(wire, definition):
    registry = PayloadRegistry(definition)
    return InformationObject.model_validate_json(wire, context=registry)
```

Resolution uses the exact tenant/type/revision triple. An unknown type raises `unknown-payload-type`. A schema mismatch, unresolved reference, duplicate registration or attempt to replace a built-in revision raises `invalid-value`. Schema references resolve within the supplied document. Use `$defs` for shared components. The wire bundle describes the known built-in shapes. The registry supplies tenant-specific shapes at validation time. Formats declared by payload authors are JSON Schema annotations.

## State changes, commands and events

The five immutable adjacency tables are available as `eaief.model.MACHINES`. Call `transition("task", "received", "scoped")` to check an edge and obtain its destination. Unknown machines, unknown states, self-transitions and other undeclared edges raise `illegal-transition`. The task, execution and knowledge graphs retain the v2 edges. A source can move directly from `registered` to `validated` after an atomic check or enter `validating` while work is pending. Activation requires `validated`. Approval requests carry the binding and quorum, while the approval machine records `pending` and the actual decision. The v2 request marker `decided` is represented by its outcome. Authorization, fencing and writing the revision are service responsibilities.

Command classes export their operation name and idempotency key alongside their typed arguments. For example, `CreateTask` references the prompt and request envelope, while `RequestExecution` carries an `ActionIntent`. The mapping lists all the named command classes.

A state-change event type is `eaief.<aggregate>.<previous>_to_<current>.v1`. A revision notice such as `eaief.context.projected.v1` points to its subject and its witnesses. CloudEvents `id` uses the event prefix. The source is a URI-reference and the subject is the changed aggregate's identifier. The sender supplies the occurrence time. To meet the CloudEvents attribute-name rules the revision fields `created_at` and `created_by` serialize as `createdat` and `createdby`. The catalogue links every wire type to its schema. A consumer can validate against the general `Event` definition or the linked per-event definition. Outbox persistence and delivery follow in WP-03. [Event catalogue](../../contracts/v3/event_catalog.json)

## Generating and comparing contracts

```sh
eaief contracts export
eaief contracts export --output build/contracts
eaief contracts compare contracts/v3/eaief.v3.schema.json build/contracts/eaief.v3.schema.json
```

The export writes the bundle and event catalogue as sorted UTF-8 JSON with LF line endings and a final newline. The default destination is `contracts/v3/` relative to the working directory. To validate a specific record with JSON Schema, select its definition using `$ref` in the bundle. Runtime checks such as content-digest verification, cross-field equality and tenant-specific schema resolution also require the Python model or an equivalent implementation.

Comparison prints `compatible` or `breaking`. Breaking changes exit with status 1. Published fields and their required status are part of the contract. Adding an optional field or a definition is compatible. Removing a published field, narrowing an enumeration or changing its type is breaking. Documentation-only edits are compatible. The checker is conservative for changes to unrecognised validation keywords and overlapping schema alternatives. CI compares to the latest reachable stable distribution tag containing the bundle and requires a contract version increase for a breaking change. The full-history archive check runs the release comparison. A byte comparison against the checked-in export and the configured model coverage threshold run on every test platform.

## Adapter conformance kits

Import the protocols from `eaief.ports` and the kits from `eaief.ports.testing`. Each method's docstring describes its behavior and failure mode. A store unit of work provides a repository for each requested aggregate, an outbox, idempotency bindings, leases, commit and rollback. The secret provider retains the kernel's single-name resolution interface.

| Protocol | Kit | Operations |
|---|---|---|
| `Store` | `store_kit` | Begin a tenant-scoped unit of work |
| `SourceConnector` | `source_connector_kit` | Discover, fetch, search, track changes and tombstones, check ACL and lifecycle |
| `Parser` | `parser_kit` | Check media support and parse located segments |
| `Index` | `index_kit` | Upsert, delete, query and rebuild a governed projection |
| `Embedder` | `embedder_kit` | Describe capabilities and embed batches |
| `ModelProvider` | `model_provider_kit` | Describe capabilities, count tokens, complete or stream, cancel |
| `Reranker` | `reranker_kit` | Reorder visible candidates |
| `PolicyEngine` | `policy_engine_kit` | Decide, explain and load policy |
| `Tool` | `tool_kit` | Describe, submit, inspect status, read back, cancel and compensate |
| `WorkflowEngine` | `workflow_engine_kit` | Start, signal, query, cancel and resume |
| `ClaimVerifier` | `claim_verifier_kit` | Extract and assess claims against evidence |
| `SecretProvider` | `secret_provider_kit` | Resolve a secret name |
| `EventSink` | `event_sink_kit` | Publish an event |
| `Telemetry` | `telemetry_kit` | Export spans, metrics and logs |
| `Tokenizer` | `tokenizer_kit` | Count and truncate input |

Call `await tokenizer_kit.run(adapter, positive_case, refusal_case)` with async functions that take the adapter. Each kit checks async methods and their calling signatures, then runs the supplied cases in order and propagates failures. `check_surface(adapter)` performs the structural check alone. The skeletons require only the installed product. The adapter work packages supply behavioral fixtures and tests for their implementations.

The policy and event-sink kits include runnable behaviour cases under `eaief.ports.testing`. The `PolicyAuditRecord` aggregate extends the original audit shape with decision evidence. [Policy](policy.md) · [Event sinks](event-sinks.md) · [Identity](identity.md)

## Governed plans and approval requests

A proposal requires current read access to the proposed plan revision and its task, permission to use each capability, and the permissions declared by each capability. Replaying a successful proposal applies the same checks. A validator who can invoke validation but cannot read the plan or use its capabilities records a failed validation. That failure withdraws the current head's ability to authorize new intents until a validation succeeds for that head again.

An approval policy names eligible principal identifiers. The authenticated requester is excluded from the electorate. Distinct affirmative votes on the exact binding count toward quorum. Another eligible principal can add an affirmative vote before consumption and expiry after quorum has been reached. Each vote has its own record. Revocation requires a current permit for `approval.revoke` and read access to the approval. A permitted pre-consumption revocation closes the request even if the other votes still reach quorum. Their individual records retain their approved state.

While a request is pending or approved and still open, each eligible principal can record one decision on its exact binding. Once quorum is reached, another affirmative vote leaves the approved request head unchanged. A later negative vote closes the request as revoked when the stored policy gives each voter a veto. The vote reference and approval-policy digest identify the cause in both the request history and the chained audit. Without a veto the negative vote is recorded and the request remains approved. Expiry, consumption and revocation close voting. Refused decisions are audited. A revocation requested after consumption is recorded and the submitted execution retains its consumed approvals.

The submission decision uses the registered effect, the admitted classification and scope, and the destination's configured minimums. Unknown inputs fail closed. A plain permit consumes an empty approval set. One approval obligation names a single approval-policy digest. A decision with two approval obligations or with an approval obligation and another obligation is refused. The broker checks egress for the actual destination, resolves operation-specific secret references and reserves budget before every exchange, including status and readback. Under reapproval-on-resume, resume a queued execution before requesting fresh votes. The durable session boundary identifies requests created before that resume.

Submission commits the approval consumption and fenced journal entry together. A pre-submission check failure has zero external calls. An uncertain result after that commit is reconciled by status and readback. A matching independent observation with evidence is required for verification. A trusted definite refusal and a fresh authoritative observation of absence are recorded separately. Both end the attempt as an effect mismatch. A target with unavailable observations reaches manual disposition at the configured limit. A compensation uses its own intent, approvals, call and receipt. For a verified original, read its linked disposition to establish whether the correction succeeded.
