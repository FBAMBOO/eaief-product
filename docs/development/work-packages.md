# EAIEF 3 work packages

Twenty work packages deliver the design in `docs/architecture/architecture.md`. Each is one branch and one pull
request, executed by the Developer, reviewed by the Reviewer and accepted by the Architect under
`docs/acceptance/acceptance-framework.md` section 7. Section references such as "A8.4" point to the
architecture document.

Common acceptance criteria (apply to every package and are not repeated):

- C1. CI is green: lint, format, `mypy --strict`, all suites in scope, coverage threshold.
- C2. Layering rules hold; nothing imports `legacy`, `tests` or `datasets`.
- C3. Every new gate or refusal has a negative case and a positive control.
- C4. No hard-coded host, path, model name, tenant, exact version check or implementation digest.
- C5. The execution report follows the manual and states what was not run.
- C6. Public API, configuration and behaviour added by the package are documented under `docs/`.

## Dependencies

| Package | Depends on |
|---|---|
| WP-01 Product foundation | none |
| WP-02 Domain model and contracts v3 | WP-01 |
| WP-03 Persistence and tenancy | WP-02 |
| WP-04 Policy, identity and audit enforcement | WP-03 |
| WP-05 Sources, ingestion and type registry | WP-04 |
| WP-06 Catalogue, relations and bitemporal resolution | WP-05 |
| WP-07 Retrieval and indexing | WP-06 |
| WP-08 Model and embedding providers | WP-04 |
| WP-09 Requirements, gaps, sufficiency and bounded enrichment | WP-07, WP-08 |
| WP-10 Context packages | WP-09 |
| WP-11 Verification and delivery gate | WP-10 |
| WP-12 Capabilities, planning, approvals and execution broker | WP-04, WP-08 |
| WP-13 Task engine and durable workflow | WP-09, WP-10, WP-11, WP-12 |
| WP-14 Knowledge governance | WP-10, WP-13 |
| WP-15 REST service | WP-13 |
| WP-16 SDK, MCP server, gateway and handoffs | WP-15 |
| WP-17 Analytics and engineering toolkit | WP-12, WP-13 |
| WP-18 Observability and evaluation harness | WP-13 |
| WP-19 Administration, console and deployment | WP-15 |
| WP-20 Acceptance campaign and release candidate | all |

Execution order is numeric. Packages are sized so that each leaves `main` releasable.

---

## WP-01 Product foundation

**Objective.** Turn the export into an installable, testable, cross-platform Python project with a quality
pipeline, and freeze the legacy estate.

**Dependencies.** None.

**Implementation requirements.**
1. Tag the export commit `1bfb7e9` (the import of 2026-12-01) as `poc-export-2026-12-01`. Move every top-level entry of the export except `docs/`, `AGENTS.md`, `.gitattributes` and `.gitignore` into `legacy/` with `git mv`, preserving relative paths, with one mapping: the export's `README.md` becomes `legacy/README.export.md`. Add `legacy/README.md` stating that the tree is frozen, unsupported and scheduled for removal in WP-20.
2. Copy (not move) `legacy/reference-inputs/F11/contracts/` to `contracts/v2/` with a README marking it as
   historical reference.
3. `pyproject.toml`: distribution `eaief`, version `3.0.0.dev0`, `src` layout, `requires-python >= 3.11`,
   build back end `hatchling`, extras named in A3, console script `eaief`. Lock development dependencies with
   `uv` (`uv.lock` committed).
4. Package skeleton for every package in A3 with `__init__.py` and a module docstring. Implement
   `eaief.kernel` completely per A4: identifiers (prefixed UUIDv7), `Ref`, `Clock` with system and controllable
   implementations, canonical JSON and `sha256:` digests (RFC 8785), error hierarchy with problem-details
   rendering, `RequestContext`, configuration loading (defaults, `eaief.toml`, `EAIEF_*`), `SecretProvider`
   port with environment and file adapters, plugin loader over entry points with manifest validation.
5. `eaief` CLI with `--version` and `eaief config show` (secrets redacted).
6. Tooling: `ruff` (lint and format), `mypy --strict`, `pytest` with the markers of the acceptance framework,
   `pytest-cov` with the 85% threshold on implemented packages, an import-layer contract test.
7. GitHub Actions tests Linux and Windows on Python 3.11 through the newest release the locked
   dependencies support. The 2026-12-02 decision defers macOS. Jobs cover lint, types, tests, wheel and
   sdist builds, and installation from the wheel. Dependency review writes `docs/development/third-party.md`.
8. Rewrite `README.md` for the product (what it is, status, quick start, links to docs). Update `AGENTS.md`
   only by adding repository commands; keep the existing rules.

**Deliverables.** Tag, `legacy/`, `contracts/v2/`, `pyproject.toml`, `uv.lock`, `src/eaief/kernel`, skeleton
packages, CLI, tooling configuration, `.github/workflows/ci.yml`, README, third-party inventory, unit tests.

**Acceptance criteria.**
- `pip install -e ".[dev]"` and `pytest` succeed from a clean clone on Linux and Windows in CI.
- A wheel builds, installs into a clean environment, and `eaief --version` runs; the wheel contains nothing
  from `legacy/`, `tests/` or `docs/`.
- Kernel unit tests cover: identifier ordering and prefix validation; digest stability across key order and
  number formatting (property-based); problem-details rendering for every error class; configuration
  precedence; secret redaction; plugin discovery of a sample entry point and rejection of an invalid manifest.
- The import-layer test fails when a deliberately wrong import is introduced (demonstrated in a test).
- The tag exists. Every file of the tag outside `AGENTS.md`, `.gitattributes` and `.gitignore` is present under `legacy/` at the same relative path with identical mode and blob ID, with `README.md` at `legacy/README.export.md`; `legacy/README.md` is the only other file there. `python tools/check_freeze.py` verifies this in CI.

---

## WP-02 Domain model and contracts v3

**Objective.** One typed domain model that every later package uses, with generated and drift-checked
contracts.

**Dependencies.** WP-01.

**Implementation requirements.**
1. Implement `eaief.model` per A5: all type groups, commands and events as Pydantic v2 models with strict
   validation, immutability, canonical digest, and epistemic and lifecycle status enumerations.
2. Declare the task, execution, knowledge, approval and source state machines as data with one transition
   function; start from the v2 state sets.
3. Event catalogue: CloudEvents envelope, one event type per state change, schema per event.
4. `eaief contracts export` writes `contracts/v3/` (JSON Schema bundle, event catalogue; the OpenAPI document
   is added in WP-15). A contract test fails on drift. A compatibility checker classifies a schema change as
   compatible or breaking.
5. `contracts/v3/MAPPING.md`: every v2 `$defs` entry and event mapped to its v3 counterpart, or marked removed
   with a reason. Built-in payload types from the 29 v2 `Payload_*` definitions shipped as data.
6. Define every port of A6 in `eaief.ports` as a `Protocol` with docstrings, plus the skeleton of each
   conformance kit in `eaief.ports.testing`.

**Deliverables.** `src/eaief/model`, `src/eaief/ports`, `contracts/v3/`, mapping document, exporter, checker,
tests.

**Acceptance criteria.**
- Every model round-trips through JSON; digests are stable; invalid instances are rejected with a problem code
  (property-based tests over generated instances).
- For each state machine: every declared transition is accepted, every undeclared transition is rejected, and
  terminal states have no exits (exhaustive test over the state product).
- Drift test passes; a deliberate model change makes it fail; the compatibility checker flags a removed
  required field as breaking and an added optional field as compatible.
- The mapping covers 100% of the 180 v2 definitions and 26 events (checked by a test that reads `contracts/v2`).

---

## WP-03 Persistence and tenancy

**Objective.** Transactional storage for the whole model on SQLite and PostgreSQL with enforced tenant
isolation.

**Dependencies.** WP-02.

**Implementation requirements.** Per A7: SQLAlchemy Core schema, Alembic environment and initial revision;
`Store` unit of work and repositories for every aggregate; immutable revisions with optimistic concurrency;
idempotency store; transactional outbox with ordered per-aggregate delivery and a dispatcher; leases;
content-addressed blob store; hash-chained audit log with `eaief audit verify`; PostgreSQL row-level security
bound to a per-transaction setting; `eaief migrate upgrade|current|check`. The store conformance kit is
completed and run against both adapters. PostgreSQL tests use a container and are skipped with a clear reason
when no container runtime exists.

**Deliverables.** `src/eaief/adapters/storage/{sqlite,postgres}`, `migrations/`, conformance kit, tests.

**Acceptance criteria.**
- The conformance kit passes on SQLite and PostgreSQL.
- Cross-tenant negative suite: for every repository method, a context of tenant B can neither read, list,
  count, update nor delete rows of tenant A; on PostgreSQL the same holds when the repository filter is
  bypassed with raw SQL through the application role.
- Idempotency: same key and fingerprint returns the stored response; same key with a different fingerprint
  conflicts; 50 concurrent identical commands produce one effect.
- Outbox: a state change and its events commit or roll back together; after a simulated crash between commit
  and dispatch every event is delivered at least once and in order.
- Audit chain: verification passes on an untouched log and fails on an edited, deleted or reordered record.
- Migrations: upgrade from empty and `check` reports no pending model changes.

---

## WP-04 Policy, identity and audit enforcement

**Objective.** The single enforcement layer that every later service uses.

**Dependencies.** WP-03.

**Implementation requirements.** Per A8.9 and A8.16 (identity part): tenants, principals, roles and API keys;
`PolicyEngine` built-in attribute-based engine with YAML rules, default deny, obligations and explanations;
policy bundles versioned as immutable revisions; a `enforce(ctx, action, resource)` helper that records the
decision in the audit log and raises a problem on deny; data classification lattice and egress destinations as
resources; risk classification function; Cedar and OPA adapters behind extras with the conformance kit; event
sinks (in-process, webhook with signing, log).

**Deliverables.** `services/policy`, `services/admin` (identity), `adapters/policy`, `adapters/events`, default
policy bundle, policy authoring guide, tests.

**Acceptance criteria.**
- Decision table tests: permit, deny, obligations, unknown attribute (deny), no matching rule (deny),
  conflicting rules (deny wins).
- Every decision produces one audit record with the rule identifiers and a resolvable policy revision.
- The conformance kit passes for the built-in engine and for Cedar when the extra is installed; the same
  decision table yields the same results on both.
- A change of policy revision takes effect for the next decision without restart and is itself audited.

---

## WP-05 Sources, ingestion and type registry

**Objective.** Register real sources, ingest incrementally with provenance, and manage versioned types.

**Dependencies.** WP-04.

**Implementation requirements.** Per A8.1 and A8.2: source registry and lifecycle; connector plugins
`filesystem`, `http`, `sql` (SQLAlchemy-reachable databases, read-only), `git`, `memory`; parser plugins for
text, Markdown, HTML, CSV, JSON and JSON Lines, with PDF and office formats in extra `docs`; incremental
ingestion with cursors and tombstones; provenance on every object; quarantine; shared outbound HTTP client
with allow-list, private-address blocking, redirect and size limits; type registry with compatibility
classification, preview and migration. Seeded generators for the S1 corpus and the S2 databases under
`datasets/`.

**Deliverables.** `services/sources`, `services/registry`, `adapters/sources`, `adapters/parsers`, datasets,
connector author guide, tests.

**Acceptance criteria.**
- The source conformance kit passes for every built-in connector.
- Incremental ingestion: add, change and delete at the source are reflected as new revisions and tombstones;
  a rerun with no change writes nothing (idempotent).
- Every object resolves to source, snapshot, locator and content digest.
- Negative: a connector cannot set its own authority; a request to a private address, a disallowed host or
  through a redirect to one is refused; an oversized or malformed document is quarantined, not ingested.
- Type registry: backward-compatible change accepted; breaking change requires a new major version; migration
  preview equals the applied result.
- AC-02 positive and negative cases pass for file, SQL, HTTP and repository sources.

---

## WP-06 Catalogue, relations and bitemporal resolution

**Objective.** Resolve what is true, as of when, as known when, with explicit conflict and unknown outcomes.

**Dependencies.** WP-05.

**Implementation requirements.** Per A8.3: entities, definitions, relations and equivalences with evidence;
bitemporal `resolve`; conflict objects and lifecycle; entity matching with proposals and authoritative rules;
optional semantic-model import as a source of definitions. Re-home the resolution logic of
`legacy/src/eaief/catalog` and `relations` to the new model.

**Deliverables.** `services/catalog`, S2 trap sets (look-alike entities, overlapping validity, late
corrections), tests, independent oracle for temporal resolution.

**Acceptance criteria.**
- Property-based test: for generated histories, `resolve` equals the independent oracle for every
  `(as_of, known_at)`.
- Equally authoritative contradictory records yield `conflict` with both witnesses; no record yields
  `unknown`; neither is ever returned as a fact.
- False-merge rate 0 on the trap set; declared authoritative matches are linked.
- AC-01 (model absent), AC-03 and AC-04 catalogue-level cases pass.

---

## WP-07 Retrieval and indexing

**Objective.** Policy-aware hybrid retrieval over federated sources and governed indexes.

**Dependencies.** WP-06.

**Implementation requirements.** Per A8.5: `Index` adapters for SQLite FTS5 and PostgreSQL full-text, with
optional vector search (`sqlite-vec`, `pgvector`); `Embedder` port with a deterministic test embedder;
retrieval plans and results; federated live query; relation expansion; reciprocal-rank fusion and `Reranker`
port; ACL filtering before ranking with optional source re-verification; validity and lifecycle filters;
index rebuild; tombstone and ACL propagation to indexes.

**Deliverables.** `services/retrieval`, `adapters/index`, relevance judgements for S1, tests.

**Acceptance criteria.**
- The index conformance kit passes on both back ends, with and without vector search.
- On the S1 judgements, hybrid retrieval meets thresholds fixed in this package from the first measured
  baseline (recorded in the report) and never falls below lexical-only.
- A denied or tombstoned object never appears in results, counts or scores, including immediately after the
  change.
- Superseded and expired objects are excluded unless history is requested.
- Rebuild from the store reproduces the same query results.

---

## WP-08 Model and embedding providers

**Objective.** Provider-neutral model access with accounting, limits and deterministic testing.

**Dependencies.** WP-04.

**Implementation requirements.** `ModelProvider` and `Embedder` adapters: OpenAI-compatible HTTP (chat
completions and embeddings, base URL configurable so that hosted and local servers work), Anthropic Messages,
`scripted` (deterministic, replayable), and LiteLLM in an extra. Features: messages, tool calls, structured
output with schema validation, streaming, cancellation, timeouts, retries with backoff on retryable errors
only, capability negotiation, token counting labelled actual, estimated or unknown, usage and cost records as
`ModelObservation`, egress enforcement before every call, redaction of secrets in logs. Model identifiers come
only from configuration. Recorded-response tests for the HTTP adapters; opt-in `live_model` tests.

**Deliverables.** `adapters/models`, `adapters/embedders`, tokenizers, provider guide, tests.

**Acceptance criteria.**
- The model conformance kit passes for the scripted, OpenAI-compatible and Anthropic adapters against recorded
  responses.
- An egress deny prevents the network call (verified by a transport that fails the test if reached).
- Structured output that violates the schema is reported as an error, never coerced.
- Token counts carry their label; cost and usage are recorded per call; cancellation and timeout leave no
  dangling task.

---

## WP-09 Requirements, gaps, sufficiency and bounded enrichment

**Objective.** Decide what a task needs, what is missing and whether to proceed, within a budget.

**Dependencies.** WP-07, WP-08.

**Implementation requirements.** Per A8.4 and the budget part of A8.11: task specification from the original
prompt (model-assisted, with recorded ambiguities; deterministic when a structured specification is given);
requirement profiles as versioned data with required, conditional and optional requirements and evidence
rules; profile derivation as `candidate`; gap register with reasons; sufficiency report with the six outcomes;
budget ledger with atomic reserve, settle and expire per task, stage and tenant; enrichment loop with stop
reasons. Re-home the gate and wallet logic from `legacy/src/eaief/gates` and `budget`.

**Deliverables.** `services/requirements`, `services/budget`, profile authoring guide, default profiles for
S1 and S2, tests.

**Acceptance criteria.**
- AC-05, AC-06 and AC-07 cases pass, including: empty profile gives `not_evaluated`; a hard requirement cannot
  be satisfied by a soft rule; conditions appear in the report.
- 50 concurrent reservations against one budget never overspend (property-based and stress tests on both back
  ends); expired reservations release exactly once.
- The loop terminates for every generated scenario with one of the declared stop reasons, which matches the
  oracle.

---

## WP-10 Context packages

**Objective.** Immutable, budgeted, policy-checked context for model input.

**Dependencies.** WP-09.

**Implementation requirements.** Per A8.6: package build from sufficiency output; pins; ordering and
compression strategies as plugins with a lossless default; token accounting; classification and egress
decision per destination; untrusted-content marking; citations with locators; versioning, `reopen` and exact
`diff`; model input record; invalidation hooks for WP-14.

**Deliverables.** `services/context`, tests, context inspector data API.

**Acceptance criteria.**
- AC-08 cases pass: immutability, pins retained under every budget or an explicit blocked result, exact diff,
  no item above the destination classification in any package.
- The same inputs produce the same package digest.
- Injected instructions inside source content are delimited and marked as untrusted in the rendered model
  input (structure asserted by test).

---

## WP-11 Verification and delivery gate

**Objective.** Check claims against evidence and deliver only what is supported, without false refusals.

**Dependencies.** WP-10.

**Implementation requirements.** Per A8.7: claim model and structured answer format; `ClaimVerifier` plugins:
structured-record verifier (re-home and generalise `claim_delivery.py` and the `claim_records.py` of branch
`trial/044-typed-claims`: declarative record formats, JSON Pointer selectors, typed status, subject identity,
authority, validity), citation-entailment verifier over the `ModelProvider` port, numeric recomputation
verifier; delivery gate with dispositions; reasoning certificates; raw and delivered answers stored
separately; counters for both error kinds. Follow the defect procedure for case 041 and record both
investigations.

**Deliverables.** `services/verification`, S1 claim set with answer key (including the case 041 pair and its
positive control), tests.

**Acceptance criteria.**
- AC-19: on the S1 claim set with the scripted provider, unsupported-claim delivery rate 0 and false-refusal
  rate 0; the confusion matrix is produced by the harness.
- Case 041 regression is `withheld` and its positive control is `delivered`; a question outside any known
  format is assessed (`not_verifiable` handled by policy), never passed as not applicable.
- A withdrawn, draft, out-of-period or wrong-subject record never supports a claim; status comes from typed
  fields (a label containing "no" or "not" does not change the outcome).
- The gate never returns an answer different from the raw answer except by removal or marking under
  `qualified`.
- AC-17 claim-to-source chain resolves for every delivered claim.

---

## WP-12 Capabilities, planning, approvals and execution broker

**Objective.** Governed actions: plan, approve, execute exactly once, verify and compensate.

**Dependencies.** WP-04, WP-08.

**Implementation requirements.** Per A8.8, A8.9 (approvals) and A8.10: capability registry; `Tool` adapters
for HTTP, SQL statement, Python callable and MCP tool; plans as immutable revisions; action intents with
canonical digests; approval requests and policies; broker with journal, idempotency, fencing, the execution
state machine, readback verification, unknown-effect reconciliation and compensation; a mock external system
for S4 with fault injection. Re-home logic from `legacy/src/eaief/approval`, `planning`, `execution` and
`reconciliation`.

**Deliverables.** `services/capabilities`, `services/planning`, `services/approvals`, `services/execution`,
`adapters/tools`, S4 simulator, tests.

**Acceptance criteria.**
- AC-12 cases pass: no effect without required approval; changed intent, plan or decision invalidates the
  approval; expired and self-approval rejected; N-of-M honoured.
- AC-13 cases pass: with a crash injected at every journal point and with concurrent duplicate submissions,
  the simulator records zero duplicate effects; unknown outcomes reconcile by readback; compensation completes
  and is receipted.
- A non-idempotent tool is never retried blindly.
- The tool conformance kit passes for every built-in adapter.

---

## WP-13 Task engine and durable workflow

**Objective.** The end-to-end pipeline as a durable, resumable, budgeted task in all three control modes.

**Dependencies.** WP-09, WP-10, WP-11, WP-12.

**Implementation requirements.** Per A8.11 and A9: `Engine` composition root; stage functions RUN-01 to
RUN-21; `local` durable workflow engine with step checkpoints, leases, timers, signals, cancellation and
resume; human steps (clarification, approval, review); control modes and explicit degradation; task state
machine and operations; Temporal adapter behind an extra. Embedded quick start in the README.

**Deliverables.** `engine`, `adapters/workflow`, embedded API `eaief.Engine`, end-to-end tests for S1, S2 and
S4 in embedded mode, tests.

**Acceptance criteria.**
- S1, S2 and S4 complete end to end on SQLite and PostgreSQL with the scripted provider and match their answer
  keys.
- Killing the process after each stage and restarting resumes from the last checkpoint with no repeated side
  effect and the same final result.
- The workflow conformance kit passes for the local engine.
- Each control mode enforces its mandatory gates; an adapter declaring a lower capability causes a recorded
  degradation, not a silent bypass.
- Every stage emits its catalogued events and spans; the task is fully reconstructable from the store.

---

## WP-14 Knowledge governance

**Objective.** Reviewed promotion of knowledge and complete invalidation on change.

**Dependencies.** WP-10, WP-13.

**Implementation requirements.** Per A8.12: lifecycle service; promotion policies; feedback intake and
candidate knowledge from RUN-21; dependency recording for every consumer; invalidation propagation to context
packages, caches, open tasks and delivered results; tombstones and holds; restore. Re-home
`legacy/src/eaief/knowledge`.

**Deliverables.** `services/knowledge`, S6 dataset, tests.

**Acceptance criteria.**
- AC-15 and AC-16 cases pass: unreviewed knowledge is never used as active; after revocation zero further use;
  every recorded dependant is invalidated or flagged; deleted source objects are unreachable from indexes,
  caches and packages.
- A hold blocks deletion; release of the hold allows it; both are audited.

---

## WP-15 REST service

**Objective.** The complete `/v3` service with authentication and generated OpenAPI.

**Dependencies.** WP-13 (WP-14 operations are added when present).

**Implementation requirements.** Per A10: FastAPI application over the engine; every v2 operation implemented
or retired in the mapping; problem details; idempotency keys; ETags; cursor pagination; operations; server-sent
events; authentication by API key and by OIDC bearer token with JWKS verification; rate and size limits;
health and readiness; `eaief serve`; OpenAPI exported to `contracts/v3/openapi.json` with drift and
compatibility checks; property-based API tests generated from the OpenAPI document.

The REST key operation registers a public identifier and verifier and never carries the credential secret.

**Deliverables.** `api`, OpenAPI contract, API guide, tests.

**Acceptance criteria.**
- 100% of the operations in `contracts/v3/openapi.json` have at least one positive and one negative test;
  generated API tests find no server error and no schema violation.
- Unauthenticated and wrong-tenant requests are rejected on every route (enumerated automatically).
- S1, S2 and S4 pass end to end through REST.
- `eaief init && eaief serve` reaches readiness on a clean machine with no external service.

---

## WP-16 SDK, MCP server, gateway and handoffs

**Objective.** The remaining integration modes and multi-agent collaboration.

**Dependencies.** WP-15.

**Implementation requirements.** Per A8.13 and A10: remote `Client` and `AsyncClient` with the same service
interfaces as the embedded engine; MCP server over stdio and streamable HTTP with typed tools and resources
generated from the model, per-call authentication and authorisation; OpenAI-compatible gateway with
streaming; handoff service; sample integrations for two agent hosts under `examples/`.

The SDK owns credential generation and gives the caller its complete key before registration.

**Deliverables.** `sdk`, `mcp`, `gateway`, `services/handoffs`, examples, integration guide, tests.

**Acceptance criteria.**
- AC-14 cases pass: the same task gives equivalent domain results through embedded, REST, MCP and gateway; a
  handoff cannot widen authority; an unsupported control mode degrades explicitly.
- An MCP client lists typed tools whose schemas match `contracts/v3`; there is no generic pass-through tool.
- The gateway returns the delivered answer, citations and disposition, and withholds on the case 041 input.

---

## WP-17 Analytics and engineering toolkit

**Objective.** General structured-data analysis and engineering-artefact workflows.

**Dependencies.** WP-12, WP-13.

**Implementation requirements.** Per A8.14: metric and dimension definitions as types; SQL generation
contract; `sqlglot` guard (read-only, permitted relations and columns, dialect handling, limits); semantic
checks against metric definitions; engineering workspace, declared checks, impact analysis and change
proposals; optional dbt manifest connector. Re-home what is general from `legacy/adapters/analytics` and
`engineering`.

**Deliverables.** `services/analytics`, `services/engineering`, dbt connector, S3 repository fixture, tests.

**Acceptance criteria.**
- AC-09 and AC-10 cases pass: results equal the answer key; equal-total wrong-grain queries rejected; write
  statements, unlisted relations and stacked statements rejected; artefacts that fail a check are not
  delivered.
- AC-01 full path passes with the semantic model disabled.

---

## WP-18 Observability and evaluation harness

**Objective.** Explain every run and measure quality reproducibly.

**Dependencies.** WP-13.

**Implementation requirements.** Per A8.15: OpenTelemetry adapter with GenAI attributes; metrics; structured
logging; trace and audit correlation; provenance export; evaluation harness (`eaief eval run|compare|report`)
with dataset manifests, configurations, content-addressed run ledger, independent metric computation Q01 to
Q15, preregistered comparison and the acceptance report generator. Re-home the run-ledger idea from
`legacy/src/eaief/observability`.

**Deliverables.** `adapters/telemetry`, `services/audit` (trace reader), `eval`, S8 configurations, tests.

**Acceptance criteria.**
- AC-17 and AC-18 cases pass: full chain resolution from a delivered claim; re-running a recorded
  configuration reproduces stored observations; missing or duplicate runs are detected.
- Metric implementations agree with hand-computed fixtures and do not import services.
- With telemetry disabled there is no measurable dependency on the OpenTelemetry packages.

---

## WP-19 Administration, console and deployment

**Objective.** Operate the product: administer, observe, deploy, back up and upgrade.

**Dependencies.** WP-15.

**Implementation requirements.** Per A8.16 and A10: administrative API and CLI (tenants, principals, keys,
policies, plugins, retention, holds); backup and restore; console with the nine functional views as static
assets over the REST API, accessible and keyboard-navigable; `deploy/Dockerfile` (non-root, minimal image),
compose files for SQLite and PostgreSQL; SBOM generation; operator guide; upgrade tests across schema
revisions.

**Deliverables.** `services/admin`, `console`, `deploy/`, operator guide, browser tests for the console,
tests.

**Acceptance criteria.**
- AC-20 and AC-22 cases pass.
- The container starts as non-root, passes readiness, and runs S1 end to end in compose with PostgreSQL.
- Backup then restore into an empty database reproduces every digest and the audit chain verifies.
- Each console view completes its primary task in a browser test against a seeded instance.

---

## WP-20 Acceptance campaign and release candidate

**Objective.** Prove the product against the whole acceptance framework and cut `3.0.0rc1`.

**Dependencies.** All.

**Implementation requirements.** Complete any missing acceptance, security, resilience and performance cases
for AC-01 to AC-22 and S1 to S8; sample out-of-tree plugins for each port (AC-21); performance baseline at the
declared load points; threat-model review against A11 with a test per threat; user guide, plugin author guide,
API reference; remove `legacy/`; changelog; tag.

**Deliverables.** Full suites, sample plugins, performance report, security report, guides, acceptance report
generated by the harness, release tag.

**Acceptance criteria.**
- The release gate of the acceptance framework section 8 is met, with the generated acceptance report attached
  to the pull request.
- No reference to `legacy/` remains in the repository.
