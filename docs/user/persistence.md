# Persistence and tenancy

Install the core distribution for SQLite or the `postgres` extra for PostgreSQL 14 and later. Supply a SQLite file or a SQLAlchemy database URL through `--database` or `EAIEF_DATABASE_URL`. Applications construct an engine with `database_engine`, inject a `Clock` and pass an explicit `RequestContext` to `SQLStore.begin`. The URL selects the driver. SQLite requires a file on a filesystem that supports WAL. The PostgreSQL driver loads when a PostgreSQL engine is constructed.

## Operating a database

With the database selected in the environment, run `eaief migrate upgrade` to apply the installed revisions, `eaief migrate current` to print the revision and `eaief migrate check` to compare the live schema with the adapter metadata. The initial revision is `0001`. The empty current revision prints a blank line. A pending revision or model difference makes `check` exit with status 1. Run migrations using the schema owner's connection. Run `eaief audit verify --tenant "$TENANT"` using the application connection. It prints the count on success or exits with status 1 and reports the first failing sequence. Commands work from an installed wheel in any directory.

## Transactions and revisions

The following function accepts the database path, clock, authenticated caller and initial prompt from its caller. The `transaction` context manager commits on success and rolls back on an exception. A failed mutation prevents the enclosing transaction from committing. `begin`, `commit` and `rollback` are also available for explicit lifetime management. Keep network operations outside a writer transaction except for the fenced dispatcher described below.

```python
from pathlib import Path

from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import OriginalPrompt
from eaief.ports import transaction


async def persist_prompt(
    path: Path, clock: Clock, caller: RequestContext, prompt: OriginalPrompt
) -> OriginalPrompt:
    engine = database_engine(URL.create("sqlite", database=str(path)))
    try:
        await migrate(engine, "upgrade")
        store = SQLStore(engine, clock)
        async with transaction(store, caller) as unit:
            prompts = await unit.repository(OriginalPrompt)
            await prompts.append(prompt, expected_revision=0)
        ref = Ref("other_registered", prompt.id, 1, caller.tenant)
        async with transaction(store, caller, write=False) as unit:
            return await (await unit.repository(OriginalPrompt)).get(ref)
    finally:
        await engine.dispose()
```

`repository(model)` accepts every registered v3 `Revision` type. `append(record, expected_revision)` inserts the next revision. A stale precondition raises `storage-conflict`. `get(ref)` reads one typed tenant/ID/revision identity. `history(identifier)` orders revisions by number, `list()` returns the latest revision of each identity in ID order and `count()` counts distinct identities. Physical revision rows are append-only in both databases. A missing or foreign reference raises `record-not-found`. An inconsistent canonical record raises `storage-integrity`. Supply the authoritative `PayloadRegistry` to `SQLStore(..., registry=...)` when records use custom payload definitions.

SQLite uses WAL, foreign keys and `BEGIN IMMEDIATE` for writers. Its default busy timeout is 5000 milliseconds. Pass a different positive `timeout_ms` to both `database_engine` and `SQLStore` to select a different bound. A timeout raises the retryable `storage-busy` problem. PostgreSQL writers acquire a transaction-scoped lock for the tenant. Readers share that tenant lock. This serializes allocation of revisions, sequence numbers and request effects, including concurrent first inserts. Tenants can progress independently. A hash collision on a lock can add contention. All data access still compares explicit tenant identities.

## Table design

| Table | Identity and stored data |
|---|---|
| `revisions` | Tenant, model, ID and revision form the primary key. The canonical wire bytes include authorship and dates. The v3 content digest, complete wire digest and primary state projection are checked before delivery. The projection uses the first available `state`, `status`, `lifecycle_status` or `disposition`. |
| `request_bindings` | Tenant, operation and key identify the command fingerprint and canonical response binding. The response contains the complete result reference and has its own integrity digest. |
| `leases` | Tenant, lease namespace, resource kind, ID and revision identify a holder, UTC expiry and monotonic fencing token. Release clears the holder and preserves the last fence. |
| `outbox` | Tenant, subject and sequence determine stream order. Event ID is unique within the tenant. Wire bytes, content and envelope digests and the delivery flag travel with each event. |
| `audit_entries` | Tenant and sequence identify an immutable canonical audit envelope and its chain digest. Each envelope carries the preceding chain digest. |
| `audit_heads` | One row per tenant records the terminal sequence and digest. Append updates both tables in the same transaction. |
| `transaction_scope` | The PostgreSQL migration owner's functions bind a full tenant name to a unique database transaction ID. A later transaction prunes visible, finished markers for its tenant. Concurrent live markers remain isolated. SQLite leaves this table empty. |

## PostgreSQL roles and isolation

Use a dedicated schema owned by the migration role. Set the application and migration connections' search paths to that schema. Restrict schema creation to the owner. The application role must be a non-owner without superuser, role creation, table truncation, `BYPASSRLS` or membership in the owner role. Grant the application schema usage and execution of the two installed functions. Give it the following table privileges.

| Tables | Application privileges |
|---|---|
| `revisions`, `audit_entries`, `request_bindings` | SELECT, INSERT |
| `leases`, `outbox`, `audit_heads` | SELECT, INSERT, UPDATE |
| `transaction_scope`, `alembic_version` | Managed by the migration owner |

The port filters every statement by its authenticated tenant. PostgreSQL also enables and forces row-level security with predicates for both reads and writes. On beginning a transaction, the store binds the tenant through a parameterized call. The database sets `app.tenant` locally and records the initial tenant against the transaction ID. An absent, empty or subsequently changed setting cannot deliver a foreign record. A second binding in the same transaction conflicts. The raw-SQL control checks this through a non-owner role. The database receives the identity on the **first** bind from trusted application code. That code must authenticate the caller and derive the tenant itself. Keep the application connection and arbitrary SQL execution outside the end-user interface. The migration role and database administrator remain trusted.

## Idempotency, events and leases

Open `unit.idempotency(operation)` and call `execute(command, effect)` in a writer transaction. `effect` returns a full `Ref` and should perform its database changes through that same unit. Repeat requests return the stored response. The fingerprint covers the entire wire command, operation, principal, roles, attributes, purpose and control mode. Transport request and trace IDs may change on replay. Reusing the key with a different request raises `storage-conflict`. Direct `lookup(key)` and `bind(entry)` support callers that already have a complete request fingerprint.

Append catalogued events with `unit.outbox()` in the same unit as the state change. Streams use increasing sequence numbers in commit order. `claim(holder, ttl_seconds)`, `read(claim)` and `acknowledge(claim)` operate on the oldest pending event in an available stream. `dispatch_one(store, context, sink, holder, ttl_seconds)` returns true after acknowledging one event and false if none is currently available. It first commits the lease, then checks the fence, publishes and records delivery under the tenant's writer lock. Use a bounded sink call. A slow sink delays other writes for that tenant. An interruption after publication can cause another delivery of the same event ID. Sinks must tolerate duplicates and acknowledge after accepting publication. Outbox fences use a dedicated namespace. A released or expired holder cannot acknowledge a later lease. Applications can use `unit.leases().acquire` and `release` for their own full resource identities, awaiting each unit accessor before calling its methods.

## Audit, blobs and conformance

Await `unit.audit()`, use `head()` to obtain the previous digest, then `append(record)` or `verify()`. The hash includes the tenant, sequence and complete wire audit record. Verification compares the independent head, detecting deletion of a suffix as well as a modified or reordered middle entry. An administrator who rewrites both the whole chain and its head can escape detection. External anchoring belongs to a later package.

`FileBlobStore(root).put(context, bytes)` returns a qualified SHA-256 address. `get(context, address)` verifies the bytes before delivery. Tenant names are losslessly encoded in path components under an operator-controlled root. Each tenant has its own physical copy. A writer flushes and closes a private file in the destination directory before claiming the address. Windows uses a same-directory rename that fails if the name exists. POSIX uses a hard link, so the blob root must support hard links. Concurrent writers verify the published bytes before accepting an existing address. A blob may exist before a transaction references it. Retention and garbage collection belong to later packages.

Plugin authors can run `store_kit.check_behaviour(store, StorageExample(...))` on two fresh tenant namespaces and `check_blobs(store, context, other, content)` on a fresh blob store. The test suite first uses an explicit pair of administrative and application test DSNs, `EAIEF_TEST_PG_ADMIN` and `EAIEF_TEST_PG_APP`. Otherwise, with the PostgreSQL extra installed, it tries a disposable Docker Compose server. Without a usable runtime it reports a skip. Hosted PostgreSQL jobs require execution and check the JUnit records for skipped or absent cases.
