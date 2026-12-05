# EAIEF technical review

Review date: 2026-12-01. Reviewed revision: `main` at `1bfb7e9` plus branch `trial/044-typed-claims`.
Reviewer: Architect. Scope: every tracked file class, the contract set, the planning baseline and the test estate.

## 1. Verdict

The repository is **not a largely complete product**. It is an export of a paused, enterprise-specific
research workspace. It contains:

- a strong **contract-level design** (module model M01-M16, OpenAPI v2 with 95 operations, a JSON Schema with
  180 definitions, state machines, an event catalogue and adapter port contracts), and
- a set of isolated **proof-of-concept slices**, one or more per module, each built to pass one bounded
  qualification step in a specific Windows workspace.

The slices are not composed into a running system, the public API is explicitly marked
"Reference contract only; service not implemented", and there is no runnable automated test suite outside the
original workspace. The valuable part of the estate is the design thinking and a handful of algorithms. The
correct course is to keep the contract-level design, generalise it, and build a cohesive product around it,
re-homing the algorithms that have merit. The redesign is in `docs/architecture/architecture.md`.

## 2. Method and raw observations

All figures below were measured on a clean Linux host (Python 3.14.4) from a fresh clone.

| Observation | Result |
|---|---|
| Tracked files | 1,557 (1,391 Python, 135,308 lines; 75 JSON; 31 SQL; 18 Markdown) |
| Commits, pull requests, issues, CI workflows | 1, 0, 0, 0 |
| Packaging metadata (`pyproject.toml`, `setup.py`), test configuration, container files | none |
| `tools/check_checkout.py` | passes; it runs 3 test files plus two reference-input suites |
| All 280 files under `tests/` run directly (`PYTHONPATH=src:.`, 60 s limit) | 19 exit 0, 261 fail |
| Test cases actually executed by the 19 passing files | 14 |
| Failure causes | 80 positional-argument scripts (`IndexError`), 70 missing `cryptography`, 39 harness-only entry points (`run()` needs `inputs, pg, runtime, weights, out`), 35 missing files, 13 missing `playwright`, remainder missing `psutil`, `mcp`, `openpyxl`, `duckdb` or local helpers |
| Files with hard-coded SHA-256 digests | 275 |
| Files locked to Windows (`os.name`, `win32crypt`, `.exe`, PowerShell) | 220 |
| Files that read untracked `evidence/`, `.runtime/` or `local/` paths | 425 |
| Files bound to loopback only | 144 |
| Files using `sqlite3` directly | 555 |
| Files with `async def` | 7 (none in `src/`) |
| Files with a `__main__` entry point | 1,151 |
| API operations implemented / declared | 2 / 95 (`create_task`, `get_operation`, through a Windows-only stdio worker) |

Size by area: `ops/` 808 files and 73,282 lines; `tests/` 280 files and about 25,000 lines; `src/eaief`
82 files and 8,640 lines. The product package is 6% of the Python in the repository.

## 3. What exists, by declared module

Status scale: **contract** (specified only), **slice** (isolated proof of concept), **partial** (usable logic
that needs integration), **absent**.

| Module | Declared responsibility | Found | Status |
|---|---|---|---|
| M01 Source ingestion and secure entry | 13-operation source port, ingestion, ACL, tombstones | `adapters/source/_source_port.py`, `_ingestion.py`, `metadata_http.py`, fifteen opaque `class_N` packages. The port is a SQLite ledger simulator, not a connector framework. No real file, SQL, HTTP or repository connector | slice |
| M02 Type, contract and version registry | Versioned types, migration | `src/eaief/registry` (`TypeRegistry`: register, propose, preview, migrate) on SQLite | partial |
| M03 Semantic relationships, provenance, time | Relations, evidence, bitemporal resolution | `src/eaief/catalog` (bitemporal `resolve(entity, metric, as_of, known_at)`, fact/conflict/unknown), `src/eaief/relations` | partial |
| M04 Intent, requirements, gaps, sufficiency | Requirement profiles, gap register, gates | `src/eaief/gates` (`ProfileGate.evaluate/enrich`, `DurableWallet`) | partial |
| M05 Retrieval, evidence projection, context | Retrieval plans, context packages | `src/eaief/retrieval` (hash-bound parser worker), `src/eaief/context` (context service with embedded PostgreSQL SQL, loopback model call and a fixed destination name) | slice |
| M06 Verifiable reasoning and counterevidence | Certificates, counterevidence | `src/eaief/reasoning` (certificates for one "matched-window rate/mix" computation) | slice |
| M07 Capabilities, skills, planning | Capability registry, plans | `src/eaief/planning` (`Planner.propose/reopen`) | slice |
| M08 Data queries and engineering compilation | SQL and dbt artefacts | `adapters/analytics`, `adapters/engineering` (DuckDB, fixed scenario) | slice |
| M09 Validation and acceptance | Result and evidence validation | `src/eaief/validation` (`Validator`), `src/eaief/context/claim_delivery.py` | slice |
| M10 Authorization, risk, approval, egress | PDP/PEP, approvals | `src/eaief/policy/local.py`, `src/eaief/approval` (three-party signed approval), Cedar only in `labs/` | slice |
| M11 Execution broker and effect verification | Idempotent execution, receipts, compensation | `src/eaief/execution` (`Broker`: status, submit, readback, compensate), `src/eaief/reconciliation` | partial |
| M12 Workflows, durable tasks, budgets | Durable workflow, budgets, human steps | `src/eaief/workflow` (`ShortWorkflow`), `src/eaief/budget` (`BudgetLedger`), Temporal trial under `reference-inputs/E1` | slice |
| M13 Knowledge governance and learning | Lifecycle, invalidation | `src/eaief/knowledge` (`KnowledgeService`, `KnowledgeConsumers`) | partial |
| M14 Agent, model, SDK, MCP adapters | Four integration modes, model port | `adapters/agent` (modes, reference HTTP host, 30-line MCP server exposing two generic tools), `contracts/sdk/client.py`. No model-provider abstraction | slice |
| M15 Observability, audit, benchmarking | Audit, run ledger, evaluation | `src/eaief/audit`, `src/eaief/observability` (content-addressed `RunLedger`) | partial |
| M16 Administration, change control, deployment | Tenancy, deployment, operations | `src/eaief/storage` (PostgreSQL RLS store), `ops/deploy`, PowerShell launcher | slice |

## 4. Defects and weaknesses

### 4.1 Architecture

| ID | Finding | Evidence | Consequence |
|---|---|---|---|
| A-01 | No composition root. Modules are islands with ad hoc dictionary shapes | Internal imports in `src/`: context→reasoning, planning→approval, reconciliation→execution, relations→catalog, security→storage, ui→eight packages; nothing else | No end-to-end path from request to delivered answer exists in code |
| A-02 | No shared domain model. The JSON Schema is not bound to code | 180 schema definitions; services pass untyped `dict` | Contract drift is undetectable; every caller revalidates by hand |
| A-03 | Product code imports test fixtures and operations scripts | `review_ops_fixture`, `source_registry_fixture`, `information_fixture`, `decision_fixture`, `knowledge_fixture`, `engine_v8`, `ops.deploy` imported from `src/eaief/ui` and others | The package cannot be installed or imported on its own |
| A-04 | Private-member coupling | `ContextService` calls `catalog.registry._session()` and `catalog._authorized(...)` | Any refactor of the catalogue breaks context assembly silently |
| A-05 | Duplicated variants kept side by side | `reviewed_*` twins (`reviewed_context`, `reviewed_ledger`, `reviewed_relations`, `reviewed_manager`), dated bundles `integrations/20261126` and `20261130`, `*_v2` overlays | No single source of truth for behaviour |
| A-06 | Opaque naming | `view_1`..`view_9`, `class_1`..`class_15`, `r3.py`, numeric script suffixes | Unreadable without the original workspace ledger |
| A-07 | Persistence is ad hoc | 555 files open `sqlite3` directly; tables created inline; raw PostgreSQL SQL inside services; no migrations | No upgrade path, no transactional consistency across modules |
| A-08 | Entirely synchronous, single-process, file-path-injected services | no `async` in `src/`; constructors take file paths and tokens | Cannot serve concurrent requests or scale out |
| A-09 | No configuration system, logging, error taxonomy or plugin mechanism | absent | Extension requires editing product code |
| A-10 | No packaging, CI, lint, typing or coverage | absent | No reproducible build or quality gate |

### 4.2 Portability and generality

| ID | Finding | Evidence |
|---|---|---|
| G-01 | Windows x64 only | `open_authority` raises `ValueError("Windows x64 required")`; DPAPI (`win32crypt`) in 55 files; PowerShell launcher; `python.exe` worker |
| G-02 | Exact infrastructure pins | PostgreSQL `server_version_num = '160016'`; `mcp == 1.30.0` checked at import; one GGUF model; pinned runtime zip |
| G-03 | Loopback only | 144 files bind or connect to `127.0.0.1` exclusively; grant destination must equal `SIM-local-model` |
| G-04 | Dependence on untracked custody artefacts | 425 files read `evidence/`, `.runtime/` or `local/`; the service reads `evidence/core/inventory-01/service314.jsonl.gz` |
| G-05 | Custody ceremony inside product logic | 275 files embed digests; signature and sign-off steps gate ordinary function |
| G-06 | Enterprise environment assumed | Fabric, OneLake, SSRS and dbt as the reference environment; one PostgreSQL login per tenant; site-release and named-signatory concepts |
| G-07 | Scenario-fitted logic | `claim_delivery.py` recognises one English instruction grammar ("compare X with Y", "if the F is 'v', use 'opt'") and three-option answers; the reasoner certifies one metric computation |

### 4.3 Correctness and security observations

| ID | Finding |
|---|---|
| C-01 | Claim verification works only for the benchmark question shape. A question outside the grammar returns `not_applicable` and the raw answer is delivered unchecked. This is the containment gap behind case 041: the index knew that the requested pair had no applicable final finding, yet a definitive answer could still be delivered |
| C-02 | Record status is inferred from label words ("draft", "not", "no", "pending"). A label such as "No-objection finding" is classified as not final. Status must come from typed record fields and source authority, which is what `trial/044-typed-claims` begins to do |
| C-03 | The context service accepts a token budget up to 65,536 and one destination, hard-coded. Egress policy is a string comparison, not a policy decision |
| C-04 | Idempotency, tenancy and authorisation are re-implemented per module with different rules. There is no single enforcement point |
| C-05 | The reference MCP server exposes `invoke(operation, arguments)`, a generic pass-through. Tool-level authorisation and schemas are invisible to the client |
| C-06 | Tests assert on evidence files and digests rather than behaviour, so they cannot detect regressions after any legitimate change |
| C-07 | The audit trail is per-module SQLite tables with no integrity chain across modules |

### 4.4 Testing and acceptance

- The acceptance baseline (18 criteria, 54 system cases, 6 scenarios, 14 quality metrics, 7 non-functional
  requirements) is sound in intent. Every case is `not_run` and every criterion is unaccepted.
- The 160 task cards and the 588-node dependency graph describe a custody process (indexes of signatures,
  sign-off tasks, named sessions), not engineering work. They are not carried forward.
- The scenarios are tied to one synthetic enterprise (employee productivity analytics on a Fabric-style stack).
- There is no unit, contract, integration or end-to-end layer that runs from a clean checkout.

## 5. Enterprise-specific requirements and their general-purpose replacements

| Original constraint | Decision | General-purpose replacement |
|---|---|---|
| Windows x64 portable runtime, PowerShell launcher, DPAPI secrets | Revised | Linux, macOS and Windows; `pip install`; container image; pluggable secret provider (environment, file, OS keyring, external vault). **2026-12-05 scope note.** The current cycle supports Linux and defers Windows and macOS. |
| PostgreSQL 16.16 exact build, one login per tenant | Revised | SQLite with zero infrastructure by default; PostgreSQL 14 or later for scale; tenant column plus row-level security bound to a session setting |
| Local GGUF model through a loopback receiver | Revised | Provider-neutral model port; OpenAI-compatible and Anthropic adapters built in; local servers reached through the OpenAI-compatible adapter |
| Fabric, OneLake, SSRS and dbt as the reference environment | Revised | Generic SQL, file, HTTP and repository connectors in core; dbt manifest reader as an optional connector; vendor connectors as external plugins |
| Signed-byte custody, hard-coded digests, named signatories, site release | Removed from product logic | Tamper-evident audit chain, content digests on immutable artefacts, optional detached signatures through a plugin |
| Three-party signed approval | Revised | Configurable approval policy: N-of-M approvers, separation of duties, expiry, binding to the action digest |
| Language requalification ritual and `english-acceptance.json` | Removed | Language-neutral core; language-specific behaviour limited to tokenisation and analyzers behind ports; one acceptance suite |
| 160 custody task cards, 588-node graph, sign-off tasks | Replaced | Twenty work packages in `docs/development/work-packages.md` |
| "Enterprise" in the product name and data model (`enterprise_data_mandatory`, site subjects) | Revised | The acronym is kept as a name. The product is described as an evidence-and-governance framework for AI agents in any organisation or application |
| CASE-01 employee productivity as the primary scenario | Replaced | Eight domain-neutral scenarios in `docs/acceptance/acceptance-framework.md` |
| Ontology as an assumed enterprise asset | Kept as optional | Operation without an ontology remains an acceptance criterion |

## 6. What is carried forward

| Asset | Origin | Use in the redesign |
|---|---|---|
| Module model M01-M16 and the 21-stage run protocol | `reference-inputs/F11/contracts/modules.json`, requirements baseline | Package structure and pipeline stages |
| OpenAPI v2, JSON Schema, state machines, event catalogue, adapter port lists | `reference-inputs/F11/contracts` | Starting point for contracts v3 |
| Bitemporal resolution with fact, conflict and unknown outcomes | `src/eaief/catalog` | Catalogue service |
| Sufficiency gate with Ready, Conditional, Blocked and bounded enrichment budget | `src/eaief/gates`, `src/eaief/budget` | Requirements service and budget ledger |
| Immutable, versioned, token-budgeted context packages with pin, reopen and diff | `src/eaief/context` | Context service |
| Separation of the raw answer from the delivered answer; typed-claim checking | `src/eaief/context/claim_delivery.py`, `trial/044-typed-claims` | Verification service and delivery gate |
| Approval bound to the canonical digest of the action | `src/eaief/approval`, `src/eaief/planning` | Approval service |
| Execution journal, unknown-effect reconciliation, compensation, fencing | `src/eaief/execution`, `src/eaief/reconciliation` | Execution broker |
| Knowledge lifecycle with consumer invalidation, tombstones and holds | `src/eaief/knowledge` | Knowledge service |
| Row-level security for tenant isolation | `src/eaief/storage` | PostgreSQL storage adapter |
| Content-addressed run ledger; preregistered comparisons; independent recomputation | `src/eaief/observability`, `ops/` evaluation family | Evaluation harness |
| Acceptance criteria AC-01..AC-18, quality metrics Q01-Q14, NFR-01..NFR-07 | `baseline-revisions/CR-F2-005/acceptance.json` | Generalised in the new acceptance framework |
| Dual investigation rule (point of failure and point of containment) | `AGENTS.md` | Defect procedure in the development manual |

Everything else (`ops/`, `experiments/`, `labs/`, `integrations/`, dated bundles, custody baselines) is
historical. It moves to `legacy/` in work package WP-01 and is deleted from the default branch in WP-20; the
tag `poc-export-2026-12-01` preserves it.

## 7. Open-source references

Licences and activity were read from the GitHub repository metadata and the PyPI index on 2026-12-01.
"Adopt" means a runtime or development dependency. "Reference" means the approach is studied and reimplemented;
no code is copied. Exact versions are resolved and locked by the Developer in WP-01.

| Area | Project | Licence | Use |
|---|---|---|---|
| Web service | fastapi/fastapi, uvicorn | MIT, BSD-3-Clause | Adopt (extra `server`) |
| Data model | pydantic/pydantic, pydantic-settings | MIT | Adopt |
| Persistence | sqlalchemy/sqlalchemy, sqlalchemy/alembic, aiosqlite | MIT | Adopt |
| PostgreSQL driver | asyncpg | Apache-2.0 | Adopt (extra `postgres`). psycopg is LGPL-3.0 and is supported by URL but not shipped as a default |
| Vector search | asg017/sqlite-vec, pgvector/pgvector | Apache-2.0 or MIT, PostgreSQL licence | Adopt as optional extras |
| SQL analysis | tobymao/sqlglot | MIT | Adopt (extra `sql`) |
| Canonical JSON | trailofbits/rfc8785.py | Apache-2.0 | Adopt |
| Schema validation | python-jsonschema/jsonschema | MIT | Adopt |
| Signatures and JWT | pyca/cryptography, pyjwt | Apache-2.0 or BSD-3-Clause, MIT | Adopt (extra `crypto`) |
| HTTP client | encode/httpx | BSD-3-Clause | Adopt |
| Agent protocol | modelcontextprotocol/python-sdk | MIT | Adopt (extra `mcp`) |
| Model access | BerriAI/litellm | MIT for the open-source tree; the repository also holds a separately licensed enterprise directory | Optional adapter only; never imported by core |
| Model access | pydantic/pydantic-ai | MIT | Reference for provider-neutral request and tool-call shapes |
| Policy | cedar-policy/cedar (`cedarpy` binding) | Apache-2.0 | Optional adapter |
| Policy | open-policy-agent/opa, openfga/openfga, casbin/pycasbin | Apache-2.0 | OPA as optional HTTP adapter; the others as reference for relationship-based access |
| Durable execution | dbos-inc/dbos-transact-py | MIT | Reference for database-checkpointed steps |
| Durable execution | temporalio/sdk-python | MIT | Optional adapter |
| Agent graphs | langchain-ai/langgraph | MIT | Reference for checkpoint and interrupt semantics |
| Telemetry | open-telemetry/opentelemetry-python | Apache-2.0 | Adopt (extra `otel`), GenAI semantic conventions |
| Lineage | OpenLineage/OpenLineage | Apache-2.0 | Reference; optional export |
| Events | cloudevents/sdk-python | Apache-2.0 | Reference; the envelope is implemented in the domain model |
| Plugins | pytest-dev/pluggy | MIT | Reference; plugins use `importlib.metadata` entry points |
| Temporal knowledge | getzep/graphiti | Apache-2.0 | Reference for bitemporal edges and invalidation |
| Graph retrieval | microsoft/graphrag, run-llama/llama_index, deepset-ai/haystack | MIT, MIT, Apache-2.0 | Reference for hybrid retrieval and pipeline composition |
| Agent memory | mem0ai/mem0, letta-ai/letta | Apache-2.0 | Reference for memory promotion and revocation |
| Grounding | Liyan06/MiniCheck | Apache-2.0 | Reference for claim-level support checking |
| Evaluation | UKGovernmentBEIS/inspect_ai, explodinggradients/ragas, confident-ai/deepeval | MIT, Apache-2.0, Apache-2.0 | Reference for task, solver and scorer structure and for metric definitions |
| Testing | pytest, hypothesis, schemathesis, testcontainers-python | MIT, MPL-2.0, MIT, Apache-2.0 | Adopt (development only) |
| Quality | astral-sh/ruff, python/mypy | MIT | Adopt (development only) |

No project with a copyleft or source-available licence is a mandatory dependency. Hypothesis (MPL-2.0) is used
unmodified and only in development.

## 8. Limits of this review

- The Windows workspace, its PostgreSQL instance, model weights and untracked `evidence/` tree were not
  available, so no legacy slice was exercised against its original harness. Conclusions about slices rest on
  source reading and on the clean-checkout runs above.
- `ops/` was classified by static analysis and sampling (script families `verify_system_*`,
  `system_evaluation_*`, `system_retrieval_*`, `f4_*`), not read line by line.
- Open-source projects were assessed from metadata and prior knowledge of their design; their source was not
  audited. Each work package that adopts one repeats the licence check against the locked version.
