# EAIEF 3 architecture and technical design

Status: approved design baseline for work packages WP-01 to WP-20. Supersedes the v2 design candidate under
`reference-inputs/F11`. Changes to this document go through a pull request approved by the Architect.

## 1. Product definition

EAIEF is a framework that makes AI agents **evidence-backed and governed**. For any task an agent is asked to
perform, EAIEF determines what information the task needs, obtains it from registered sources under policy,
decides whether it is sufficient, assembles a bounded and reproducible context, checks the agent's claims and
actions against the evidence before they are delivered or executed, and records everything needed to explain
and reproduce the result.

It is a general-purpose product. It assumes no particular industry, data platform, model vendor, agent
framework, operating system or language. A single developer can run it from `pip install` with no external
services; an organisation can run it as a multi-tenant service on PostgreSQL.

### 1.1 Design principles

| ID | Principle | Consequence in this design |
|---|---|---|
| P1 | Agent-agnostic and model-agnostic | Agents and models are reached only through ports. Core never imports a vendor SDK |
| P2 | Contract-driven | One typed domain model is the source of truth. OpenAPI, JSON Schema, MCP tool schemas and SDK types are generated from it and checked for drift |
| P3 | Ports and adapters | Every external dependency (storage, source, model, policy engine, tool, workflow engine, secret store, telemetry) is a port with at least one built-in adapter and a conformance test kit |
| P4 | Zero-infrastructure default, same semantics at scale | SQLite and in-process components by default; PostgreSQL and external engines by configuration; identical behaviour verified by one test suite run against both |
| P5 | Federated first | Sources are queried in place. Copies (indexes, caches) are governed projections with provenance, ACL and invalidation |
| P6 | Explicit uncertainty | Unknown, conflicting, expired and unverified are first-class outcomes. Nothing is silently defaulted |
| P7 | Bounded everything | Enrichment loops, token use, cost, time, tool calls and retries are budgeted with atomic reservation |
| P8 | Default deny at one enforcement layer | Every read, egress, action and promotion passes a policy enforcement point backed by one decision interface |
| P9 | Immutable, addressable artefacts | Context packages, plans, decisions, receipts and evidence are immutable revisions with canonical digests |
| P10 | Withhold rather than substitute | An unsupported answer is withheld or qualified, never replaced by a different answer; a supported answer passes. The two outcomes are measured separately |
| P11 | Ontology optional | A semantic model improves resolution but is never required |
| P12 | Observable and reproducible | Every stage emits events, traces and audit records sufficient to replay the decision |

### 1.2 Out of scope

EAIEF is not an agent framework, a vector database, a workflow product or a model gateway. It integrates with
those through ports and ships minimal built-in implementations so that it works alone.

## 2. System context and integration modes

```
            +-----------------------------+
 agents --> |  Interfaces                 |   embedded SDK | REST /v3 | MCP server | gateway proxy | CLI | console
            +-----------------------------+
            |  Engine (task pipeline)     |   stages RUN-01..RUN-21, control modes, budgets
            +-----------------------------+
            |  Application services       |   sources, registry, catalogue, requirements, retrieval, context,
            |                             |   verification, capabilities, planning, policy, approvals, execution,
            |                             |   knowledge, audit, evaluation, administration
            +-----------------------------+
            |  Kernel + domain model      |   identifiers, refs, time, digests, errors, events, tenancy, state machines
            +-----------------------------+
            |  Ports                      |   Store, SourceConnector, Index, ModelProvider, Embedder, PolicyEngine,
            |                             |   Tool, WorkflowEngine, SecretProvider, EventSink, Telemetry, Verifier
            +-----------------------------+
            |  Adapters (built in / plugin)|  sqlite, postgres, filesystem, http, sql, git, openai-compatible,
            +-----------------------------+   anthropic, builtin policy, cedar, opa, local workflow, temporal, otel
```

Integration modes, all backed by the same `Engine`:

| Mode | Interface | Typical use |
|---|---|---|
| Embedded | `eaief.Engine` in the host process | A Python agent calls `engine.tasks.run(...)` or individual services |
| Service | REST `/v3` plus server-sent events | Any language; multi-tenant deployment |
| Agent tool | MCP server (stdio and streamable HTTP) with typed tools | Agent hosts that speak MCP |
| Gateway | OpenAI-compatible chat-completions proxy | Existing applications get enrichment and verification without code changes |
| Orchestration | `eaief_controlled` tasks that drive agents through the workflow engine | EAIEF owns the control flow |

Control modes (from the v2 adapter contract, kept): `agent_autonomous` (EAIEF advises and records; the agent
decides), `hybrid` (EAIEF gates sufficiency, delivery and actions; the agent plans), `eaief_controlled` (EAIEF
runs the pipeline and brokers every action). A deployment sets the minimum control mode per task type and risk
class. An adapter that cannot honour a mode must declare it; the engine then degrades explicitly and records it.

## 3. Repository and package layout

```
pyproject.toml            single distribution "eaief", src layout, extras per adapter family
src/eaief/
  kernel/                 ids, refs, clock, canonical JSON and digests, errors, config, tenancy context, plugin loader
  model/                  Pydantic domain model, state machines, events, commands
  ports/                  Protocol definitions and conformance kits (importable by plugin authors)
  services/               one sub-package per application service
  engine/                 pipeline stages, control modes, composition root
  adapters/               built-in adapters: storage/, sources/, models/, policy/, tools/, workflow/, telemetry/, secrets/
  api/                    REST service (FastAPI)
  mcp/                    MCP server
  gateway/                OpenAI-compatible proxy
  sdk/                    remote client (sync and async)
  console/                operator console (static assets served by the API)
  eval/                   evaluation harness
  cli/                    `eaief` command
contracts/v3/             generated OpenAPI, JSON Schema, event catalogue, MCP tool schemas (checked in)
contracts/v2/             historical reference contracts (read-only)
migrations/               Alembic environment and revisions
tests/                    unit/, contract/, integration/, e2e/, acceptance/, perf/, security/
datasets/                 synthetic English datasets and generators with manifests
docs/                     architecture, acceptance, development, user and operator guides
deploy/                   Dockerfile, compose files
legacy/                   the 2026-12-01 export, frozen; removed in WP-20
```

Import rules, enforced by a lint contract test: `kernel` imports nothing from the package; `model` imports
`kernel`; `ports` imports `kernel` and `model`; `services` import `kernel`, `model`, `ports`; `engine` imports
services; `adapters` import `kernel`, `model`, `ports` only; interface packages import `engine`. Nothing imports
`legacy`, `tests` or `datasets`.

Python 3.11 or later on Linux for this cycle. The 2026-12-05 decision defers Windows and macOS. The core is asynchronous (`anyio`); the embedded SDK also
offers a synchronous facade. Extras: `server`, `postgres`, `vector`, `mcp`, `sql`, `otel`, `crypto`, `cedar`,
`temporal`, `litellm`, `docs` (document parsers), `dev`.

Module mapping from the v2 design:

| v2 module | Package |
|---|---|
| M01 | `services/sources`, `adapters/sources`, `adapters/secrets` |
| M02 | `services/registry` |
| M03 | `services/catalog` |
| M04 | `services/requirements` |
| M05 | `services/retrieval`, `services/context` |
| M06, M09 | `services/verification` |
| M07 | `services/capabilities`, `services/planning` |
| M08 | `services/analytics`, `services/engineering` |
| M10 | `services/policy`, `services/approvals` |
| M11 | `services/execution` |
| M12 | `engine`, `services/budget`, `adapters/workflow` |
| M13 | `services/knowledge` |
| M14 | `adapters/models`, `api`, `mcp`, `gateway`, `sdk`, `services/handoffs` |
| M15 | `services/audit`, `adapters/telemetry`, `eval` |
| M16 | `services/admin`, `cli`, `console`, `deploy/` |

## 4. Kernel

- **Identifiers**: UUIDv7 rendered with a type prefix (`tsk_`, `src_`, `obj_`, `ctx_`, ...). `Ref = {kind, id,
  revision, tenant}` as in v2.
- **Time**: all instants are UTC with microsecond precision. A `Clock` port is injected everywhere; tests use a
  controllable clock. Bitemporal fields are `valid_from`, `valid_until` (world time) and `recorded_at`,
  `superseded_at` (system time).
- **Canonical form and digests**: RFC 8785 canonical JSON, SHA-256, rendered `sha256:<hex>`. Used for artefact
  identity, approval binding, idempotency fingerprints and the audit chain.
- **Errors**: one exception hierarchy mapped to RFC 9457 problem details with stable `type` URNs
  (`urn:eaief:problem:<code>`). No bare `ValueError` crosses a service boundary.
- **Tenancy and identity**: `RequestContext {tenant, principal, roles, attributes, purpose, request_id,
  trace_id, control_mode}` is an explicit argument of every service call. No ambient globals.
- **Configuration**: `pydantic-settings`; sources in increasing priority are defaults, `eaief.toml`, environment
  (`EAIEF_*`), explicit constructor arguments. Secrets are references (`secret://provider/name`) resolved by a
  `SecretProvider`; a secret value is never logged, stored in the database or placed in a context package.
- **Plugins**: adapters register through `importlib.metadata` entry-point groups (`eaief.sources`,
  `eaief.models`, `eaief.embedders`, `eaief.policy`, `eaief.tools`, `eaief.workflow`, `eaief.verifiers`,
  `eaief.parsers`, `eaief.secrets`, `eaief.telemetry`). Each plugin ships a manifest (name, version, port,
  capabilities, configuration schema) and must pass the port's conformance kit.

## 5. Domain model and contracts

The model in `eaief.model` is derived from the v2 schema definitions, simplified and completed. Core types:

| Group | Types |
|---|---|
| Sources | `Source`, `SourceCapabilities`, `Snapshot`, `ChangeCursor`, `Tombstone`, `AuthorityScope` |
| Information | `InformationObject` (typed payload, provenance, classification, ACL, bitemporal validity, epistemic status), `TypeDefinition`, `Relation`, `Evidence`, `Conflict` |
| Task | `OriginalPrompt`, `RequestEnvelope`, `TaskSpecification`, `Task`, `TaskState`, `Operation` |
| Requirements | `RequirementProfile`, `Requirement` (required, conditional, optional; predicate; evidence rule), `Gap`, `SufficiencyReport` |
| Retrieval and context | `RetrievalPlan`, `RetrievalResult`, `ContextPackage`, `ContextItem`, `ContextDiff`, `ModelInputRecord` |
| Reasoning | `Claim`, `ClaimAssessment`, `ReasoningCertificate`, `Validation`, `Delivery` (raw answer, delivered answer, disposition) |
| Capability and action | `Capability`, `Plan`, `PlanStep`, `ActionIntent`, `PolicyDecision`, `ApprovalRequest`, `Approval`, `Execution`, `Receipt` |
| Knowledge | `KnowledgeItem`, `KnowledgeTransition`, `Feedback`, `InvalidationNotice`, `Hold` |
| Collaboration | `Handoff`, `AdapterManifest`, `ModelObservation` |
| Governance | `AuditRecord`, `Event`, `Budget`, `Reservation`, `Tenant`, `Principal` |

Rules:

1. Every persisted type has `id`, `tenant`, `revision`, `created_at`, `created_by` and a canonical `digest`.
   Revisions are immutable; an update appends a revision.
2. Epistemic status is an enumeration on every information object and claim: `observed`, `derived`, `asserted`,
   `assumed`, `unknown`, `conflicting`. Lifecycle status is separate: `raw`, `candidate`, `verified`,
   `accepted`, `active`, `superseded`, `revoked`.
3. State machines for task, execution, knowledge, approval and source are declared as data
   (`model/state_machines.py`) and enforced by one transition function. An illegal transition is a
   `urn:eaief:problem:illegal-transition` error. The v2 task and execution state sets are kept.
4. Events use the CloudEvents 1.0 envelope (`type = eaief.<aggregate>.<event>.v1`), are written to a
   transactional outbox in the same transaction as the state change, and are delivered at least once.
5. `contracts/v3/` is generated by `eaief contracts export`. CI fails if the generated output differs from the
   checked-in files, or if a change is breaking relative to the last released contract without a version bump.
   `contracts/v3/MAPPING.md` maps each v2 operation and definition to its v3 counterpart or records its removal.

## 6. Ports

All ports are `typing.Protocol` classes with async methods. Each has a conformance kit under
`eaief.ports.testing` that a plugin author runs against an adapter.

| Port | Essential operations | Built-in adapters |
|---|---|---|
| `Store` (unit of work plus repositories) | `begin`, repository per aggregate, `outbox`, `idempotency`, `leases` | `sqlite`, `postgres` |
| `SourceConnector` | `describe`, `capabilities`, `probe`, `snapshot`, `discover`, `fetch`, `search`, `change_feed`, `tombstones`, `verify_acl`, `health`, `revoke`, `close` (the v2 list, kept) | `filesystem`, `http` (REST and OpenAPI-described), `sql`, `git`, `mcp` (resources of another MCP server), `memory` (tests) |
| `Parser` | `supports`, `parse` to text segments with locators | plain text, Markdown, HTML, CSV, JSON, JSON Lines; PDF and office formats in extra `docs` |
| `Index` | `upsert`, `delete`, `query` (lexical, vector, filter), `rebuild` | SQLite FTS5 (+ `sqlite-vec`), PostgreSQL full-text (+ `pgvector`) |
| `Embedder` | `describe`, `embed` | OpenAI-compatible, deterministic hash embedder (tests) |
| `ModelProvider` | `capabilities`, `count_tokens`, `complete` (messages, tools, structured output, streaming), `cancel` | OpenAI-compatible HTTP, Anthropic Messages, `scripted` (tests), LiteLLM (optional) |
| `Reranker` | `rerank` | reciprocal-rank fusion (default), model-based (optional) |
| `PolicyEngine` | `decide(request) -> PolicyDecision`, `explain`, `load` | `builtin` rule engine, Cedar, OPA |
| `Tool` | `describe`, `submit`, `status`, `readback`, `cancel`, `compensate` (the v2 list, kept) | HTTP, SQL statement, Python callable, MCP tool |
| `WorkflowEngine` | `start`, `signal`, `query`, `cancel`, `resume` | `local` durable runner, Temporal |
| `ClaimVerifier` | `extract`, `assess` | structured-record verifier, citation-entailment verifier, numeric recomputation verifier |
| `SecretProvider` | `resolve` | environment, file, OS keyring |
| `EventSink` | `publish` | in-process bus, webhook, log |
| `Telemetry` | spans, metrics, logs | no-op, OpenTelemetry |
| `Tokenizer` | `count`, `truncate` | provider-reported, byte-pair estimate, conservative character bound |

## 7. Persistence

- SQLAlchemy 2 Core with async drivers; Alembic migrations; one logical schema for both back ends.
- **SQLite** (default): WAL mode, foreign keys on, `BEGIN IMMEDIATE` for writers, FTS5 for lexical search.
  Suitable for embedded use, development and small single-node services.
- **PostgreSQL 14+**: row-level security on every tenant table bound to `current_setting('app.tenant')`, set per
  transaction by the store; the application role has no `BYPASSRLS`. Any version check is a minimum, never an
  exact build.
- Tenant isolation is enforced twice: the repository layer always filters by `RequestContext.tenant`, and
  PostgreSQL RLS denies anything the repository missed. A dedicated negative suite attempts cross-tenant access
  through every repository method.
- Optimistic concurrency by revision. Mutating commands carry an idempotency key; the idempotency store keeps
  the request fingerprint and the response, returns the stored response on a matching replay and a conflict on a
  different fingerprint.
- Large payloads go to a content-addressed blob store (filesystem by default; object storage by plugin) and are
  referenced by digest.
- The audit log is append-only. Each record carries the digest of the previous record of the same tenant, which
  makes truncation and edits detectable. `eaief audit verify` recomputes the chain.
- Retention, legal hold and deletion are explicit services. A hold blocks deletion; deletion writes tombstones
  that propagate to indexes, caches and context packages.

## 8. Application services

### 8.1 Sources and ingestion (M01)

Sources are registered with a connector name, configuration, secret references, an authority scope (what the
source is authoritative for) and a classification ceiling. Lifecycle: `registered -> validated -> active ->
degraded -> suspended | revoked`. A connector cannot declare its own authority; an administrator assigns it.
Ingestion is incremental (change feed and tombstones), produces `raw` information objects with full provenance
(source, snapshot, locator, content digest, retrieval time, access decision), and quarantines content that
fails parsing, schema or safety checks. Outbound connections go through one HTTP client with destination
allow-listing, private-address blocking, redirect limits and size limits. Content from sources is data: it is
never interpreted as instruction, and it is marked as untrusted wherever it enters a model input.

### 8.2 Type registry (M02)

Versioned type definitions (JSON Schema plus semantic annotations: identity keys, temporal fields, units,
classification). Compatibility classes (`backward`, `forward`, `full`, `breaking`) are computed on registration.
Migrations are declarative mappings with preview and dry run. The 29 v2 payload types become built-in type
definitions shipped as data.

### 8.3 Catalogue, relations, provenance and time (M03)

Entities, definitions (for example metric definitions), relations and equivalences with evidence. Resolution is
bitemporal: `resolve(subject, attribute, as_of, known_at)` returns exactly one of `fact`, `conflict` or
`unknown`, each with the witnesses that justify it. Entity matching proposes equivalences with confidence and
never merges without either a rule that declares the match authoritative or a recorded human decision.
Conflicts are objects with their own lifecycle. An ontology or semantic model, when present, is one more
source of definitions and relations.

### 8.4 Requirements, gaps and sufficiency (M04)

A `RequirementProfile` is declarative data keyed by task type: required, conditional (with a predicate over the
task specification) and optional requirements, each with an evidence rule (authority, freshness, minimum
status, corroboration). Profiles are versioned and can be derived for an unseen task type by a model proposal
that is marked `candidate` until reviewed. The gap register lists every unmet requirement with a reason
(`missing`, `unknown`, `expired`, `conflicting`, `inaccessible`, `unverified`). The sufficiency report returns
`ready`, `conditional` (with the conditions that must be disclosed or accepted), `blocked`, `awaiting_input`,
`not_applicable` or `not_evaluated`. Enrichment is a bounded loop: each round reserves budget, pursues the open
gaps and stops on sufficiency, exhaustion, no progress, or a repeated retrieval key, recording the stop reason.

### 8.5 Retrieval (M05)

A retrieval plan names sources, methods, filters, budget and stop conditions. Methods: live federated query
through connectors, lexical index, vector index, structured catalogue lookup and relation expansion. Results
are fused by reciprocal-rank fusion and optionally reranked. Access control is applied before ranking, using
the ACL captured at ingestion and re-verified at the source when the connector supports `verify_acl` and policy
requires it. Validity and lifecycle filters exclude expired, superseded and revoked objects unless the plan
asks for history. Every result records the source, revision, access decision and retrieval outcome.

### 8.6 Context packages (M05)

A context package is an immutable, versioned selection of evidence for one model input: items with citations,
ordering, compression steps, token accounting (actual, estimated or unknown, always labelled), classification
and the egress decision for the destination model. Pinned items (hard constraints, required evidence) are never
dropped by compression; if the budget cannot hold the pins the build fails with a blocked report. `diff(v1, v2)`
lists additions, retentions, removals, replacements and invalidations. The actual model input is recorded when
the integration can observe it; unobservable parts are marked.

### 8.7 Verification and delivery (M06, M09)

This service addresses both points named in `AGENTS.md`: how the model first uses the evidence, and how the
delivery check withholds an unsupported result while letting a supported one through.

1. **Evidence use**: the context package tells the model which records are final, which are withdrawn or draft,
   and which subject pairs have no applicable finding. Status is a typed field, never inferred from label text.
2. **Claim extraction**: the answer is decomposed into claims. Structured outputs declare claims directly
   (subject identifiers, predicate, value, cited evidence). For free text, a `ClaimVerifier` extracts them.
3. **Assessment**: each material claim is checked for (a) identity: every subject identifier matches the cited
   record; (b) authority and status: the record comes from a source authoritative for the claim and is final and
   in force at `as_of` and `known_at`; (c) support: the record supports this specific conclusion; (d) conflict:
   no equally authoritative record contradicts it. Outcomes: `supported`, `unsupported`, `contradicted`,
   `not_verifiable`.
4. **Delivery gate**: the raw answer is always stored. The delivered answer is the raw answer when every
   material claim is supported; otherwise the disposition is `qualified` (unsupported parts removed or marked,
   only if the remainder is still an answer), `withheld` (pending verification, with reasons and the gaps
   opened) or `escalated`. A different answer is never substituted. A claim that no verifier can assess is
   `not_verifiable` and is treated according to policy for the task's risk class, never passed silently.
5. **Measurement**: unsupported-claim delivery and false refusal are separate counters. Every change to this
   service is tested against an original failure and a valid positive control.

Verifiers are plugins. Built in: a structured-record verifier (generalised from `claim_delivery.py` and
`claim_records.py`: declarative record formats, JSON Pointer selectors, typed status), a citation-entailment
verifier that asks a model through the `ModelProvider` port whether a cited span supports a claim, and a
numeric verifier that recomputes figures from cited data.

### 8.8 Capabilities and planning (M07)

A capability registry describes tools and skills: input and output schemas, side-effect class (`none`, `read`,
`reversible_write`, `irreversible_write`, `external_communication`), required permissions, cost and
idempotency support. A plan is a typed graph of steps with dependencies, acceptance criteria and control
points. Plans are immutable revisions; replanning creates a new revision linked to its predecessor.

### 8.9 Policy, approvals and egress (M10)

One decision interface, `PolicyEngine.decide(principal, action, resource, context)`, returning `permit`,
`deny` or `permit_with_obligations` together with the matching rules. Unknown is deny. Enforcement points:
source registration and read, retrieval, context egress to a model, tool submission, knowledge promotion,
handoff and administration. The built-in engine evaluates attribute-based rules written in YAML; Cedar and OPA
adapters are optional. Risk classification of an action combines side-effect class, data classification and
scope. An approval request binds approvers to the canonical digest of the action intent, the plan revision and
the policy decision; any change to those invalidates the approval. Approval policies are data: N of M,
separation of duties (the requester cannot approve), expiry, and re-approval on resume after a crash.

### 8.10 Execution broker (M11)

The broker is the only path to a side effect. Submission requires a permit and, where policy demands, a valid
approval. Each attempt has an idempotency key, a fencing token and a journal entry written before the call.
State machine (kept from v2): `queued -> submitted -> accepted -> business_completed -> verified`, with
`unknown_effect -> reconciling`, `effect_mismatch`, `manual`, `compensating -> compensated`. After a crash or
timeout the outcome is `unknown_effect` until a readback proves what happened; the broker never blindly
retries a non-idempotent call. Verified effects produce receipts. Compensation is itself a brokered action.

### 8.11 Task engine, workflow and budgets (M12)

The engine runs the pipeline stages (section 9) as a durable workflow. The built-in `local` engine checkpoints
each step result in the database, uses leases for single execution, and resumes after a crash from the last
checkpoint (the database-checkpoint approach, implemented natively so that it works on SQLite and PostgreSQL).
Human steps (clarification, approval, review) suspend the task with a durable timer. The budget ledger enforces
hard limits per task, stage and tenant with atomic reserve, settle and expire; a pre-call upper bound is
reserved before every model or tool call. Temporal is an optional adapter for deployments that already run it.

### 8.12 Knowledge governance (M13)

Lifecycle `raw -> candidate -> verified -> accepted -> active -> superseded | revoked`. Promotion requires the
evidence and reviews that policy demands for the knowledge class. Every consumer of a knowledge item (context
packages, cached results, derived knowledge, delivered answers) is recorded as a dependency. Supersession and
revocation propagate invalidation notices along those dependencies: caches are purged, open tasks are
re-evaluated, and delivered results are flagged for review. Feedback and agent-proposed memory enter as
`candidate` and never become active without the configured review.

### 8.13 Handoffs and multi-agent (M14)

A handoff transfers a task or sub-task between agents with an explicit package: specification, context package
reference, open gaps, budget remainder, authority granted and control mode. The receiving agent gets no more
authority than the sender had and the handoff names. Results return as claims subject to the same verification.

### 8.14 Analytics and engineering toolkit (M08)

Generalised from the Fabric and dbt scenario. Analytics: metric and dimension definitions are typed
information objects; generated SQL is parsed with `sqlglot`, restricted to read-only statements over permitted
relations and columns, checked against the metric definition (grain, filters, joins) and executed through the
SQL tool with row and time limits. Engineering: artefacts (SQL models, code changes, configuration) are produced
into a workspace, validated by declared checks (compile, test, lint, impact analysis against the catalogue) and
delivered as a change proposal. Publishing is a brokered action. dbt projects are supported by an optional
connector that reads `manifest.json`; no vendor platform is required.

### 8.15 Audit, observability and evaluation (M15)

Audit records for every policy decision, access, egress, approval, execution, promotion and administrative
change. OpenTelemetry spans per stage with GenAI semantic-convention attributes; metrics for latency, tokens,
cost, gate outcomes and verification outcomes; structured logs correlated by trace. Lineage can be exported in
W3C PROV form. The evaluation harness runs versioned datasets through declared configurations, stores raw
observations in a content-addressed run ledger, computes the quality metrics independently of the system under
test, and compares configurations with preregistered criteria.

### 8.16 Administration (M16)

Tenants, principals, roles, API keys, configuration, plugin inventory, migrations, backup and restore,
retention and holds, health and readiness. Authentication is pluggable: static API keys for development and
OIDC bearer tokens verified against a JWKS endpoint for production. A software bill of materials and a
third-party licence inventory are produced at build time.

## 9. Task pipeline

The 21 run stages are kept and grouped into engine phases. Each stage is a function
`(RequestContext, TaskState) -> StageResult` with declared inputs, outputs, events and budget use.

| Phase | Stages | Output |
|---|---|---|
| Intake | RUN-01 original prompt, RUN-02 request envelope, RUN-03 task specification | `TaskSpecification` with recorded ambiguities |
| Requirements | RUN-04 requirement profile, RUN-05 gap register | `RequirementProfile`, `Gap[]` |
| Enrichment (bounded loop) | RUN-06 discovery, RUN-07 retrieval plan, RUN-08 retrieval, RUN-09 normalisation and conflict detection, RUN-10 derivation, RUN-11 sufficiency | `SufficiencyReport` |
| Context | RUN-12 context package v1, RUN-13 model input record | `ContextPackage` |
| Plan and act | RUN-14 plan, RUN-15 artefact generation and pre-execution checks, RUN-16 controlled execution, RUN-17 new gaps and replanning, RUN-18 context package vN | `Plan`, `Execution[]`, `Receipt[]` |
| Validate and deliver | RUN-19 validation and claim verification, RUN-20 delivery | `Validation`, `Delivery` |
| Learn | RUN-21 feedback, evaluation, candidate knowledge | `Feedback`, `KnowledgeItem[]` (candidate) |

In `agent_autonomous` mode the agent calls stages as services and the engine records; in `hybrid` the sufficiency
gate (RUN-11), pre-execution checks (RUN-15) and delivery gate (RUN-19) are mandatory; in `eaief_controlled`
the engine drives every stage.

## 10. Interfaces

- **REST `/v3`**: resource-oriented, generated OpenAPI 3.1, problem details, `Idempotency-Key` on every
  mutating request, `ETag` and `If-Match`, cursor pagination, long-running commands as `Operation` resources,
  server-sent events for task progress. The v2 resource set is kept; all 95 operations are implemented or
  explicitly retired in `contracts/v3/MAPPING.md`.
- **MCP server**: typed tools, one per supported operation (for example `eaief_task_create`,
  `eaief_context_get`, `eaief_gap_list`, `eaief_claims_verify`, `eaief_action_submit`), with JSON Schemas
  generated from the domain model, plus resources for context packages and evidence. No generic pass-through
  tool. Each call is authenticated and authorised as its principal.
- **Gateway**: accepts chat-completions requests, runs intake to context for the last user turn, calls the
  configured upstream model with the context package, verifies the answer, and returns the delivered answer
  with citations and the disposition in response metadata.
- **SDK**: `eaief.Engine` (embedded) and `eaief.sdk.Client` / `AsyncClient` (remote) expose the same service
  interfaces, so code moves between embedded and service modes by changing construction only.
- **CLI**: `eaief init | serve | mcp | migrate | source | task | audit | eval | contracts | admin`.
- **Console**: tasks, sources, information explorer, context inspector, plan review, approval inbox, recovery,
  knowledge and evaluation views over the REST API (the nine legacy views, renamed by function).

## 11. Security model

Threats addressed: cross-tenant access, privilege escalation through agents or handoffs, prompt injection
through source content and tool results, data exfiltration through model or tool egress, server-side request
forgery through connectors, replay and duplicate effects, tampering with audit or evidence, secret leakage.
Controls: default-deny policy at every enforcement point; tenant isolation in two layers; untrusted-content
marking and instruction isolation in context packages; egress decisions per destination and classification;
network allow-listing in the shared HTTP client; idempotency and fencing in the broker; approval binding to
digests; hash-chained audit; secrets by reference; dependency and licence scanning in CI.

## 12. Non-functional targets

| Area | Target |
|---|---|
| Security | Zero unauthorised reads, writes, promotions, egress events and cross-tenant accesses on the negative suite |
| Correctness | 100% retention of pinned items; zero false permits; reference results matched on the golden datasets |
| Reliability | Zero duplicate side effects under crash, retry and concurrency tests; unknown outcomes stay pending until read back |
| Resource control | Hard budgets enforced; every token count labelled actual, estimated or unknown |
| Performance (reported, with regression thresholds set from the first baseline) | Load points 1k, 10k and 100k objects; 1, 10 and 50 concurrent tasks; P50, P95, P99 per stage, excluding model latency |
| Maintainability | Contract compatibility checks, migration upgrade tests, SBOM and licence inventory, statement coverage of at least 85% in `kernel`, `model`, `services` and `engine` |
| Portability | The full non-container suite passes on Linux, Python 3.11 to the newest supported release. The 2026-12-05 decision defers Windows and macOS. |
| Data governance | Encryption in transit; at-rest encryption delegated to the storage back end and documented; retention, hold and deletion verified by tests |

## 13. Decisions

| ID | Decision | Alternatives rejected and why |
|---|---|---|
| D-01 | Rebuild as one cohesive package around the v2 contracts; freeze the export under `legacy/` | Incremental repair of the export: 94% of it is workspace tooling and it has no composition root |
| D-02 | Pydantic models are the contract source of truth; schemas are generated and drift-checked | Hand-maintained JSON Schema as source: it was never bound to code in v2 |
| D-03 | Async core with a sync facade | Sync core: blocks on model and connector I/O and cannot serve concurrent tasks |
| D-04 | SQLAlchemy Core and Alembic over SQLite and PostgreSQL | Raw SQL per module (the legacy state); a document store (weaker transactional guarantees for outbox and idempotency) |
| D-05 | Native database-checkpointed workflow runner behind a port; Temporal optional | Mandatory Temporal: breaks the zero-infrastructure default |
| D-06 | Built-in attribute-based policy engine behind a port; Cedar and OPA optional | Mandatory external policy engine: same reason; hard-coded checks: not extensible |
| D-07 | Built-in OpenAI-compatible and Anthropic model adapters; LiteLLM optional | LiteLLM as a core dependency: large transitive surface and mixed licensing in its repository |
| D-08 | Entry-point plugins with conformance kits | In-tree adapters only: not extensible by third parties |
| D-09 | Tenant column plus RLS bound to a session setting | One database login per tenant: operationally heavy and specific to the original site |
| D-10 | Verification as a plugin port with a mandatory delivery gate | Benchmark-specific grammar in core (the legacy state) |
| D-11 | No licence file is added by the redesign; the repository stays private and unlicensed until the owner chooses a licence | Choosing a licence is the owner's decision |
