# Persistence and tenancy

Install the core distribution for SQLite or the `postgres` extra for PostgreSQL 14 and later. Supply a SQLite file or a SQLAlchemy database URL through `--database` or `EAIEF_DATABASE_URL`. Applications construct an engine with `database_engine`, inject a `Clock` and pass an explicit `RequestContext` to `SQLStore.begin`. The URL selects the driver. SQLite requires a file on a filesystem that supports WAL. The PostgreSQL driver loads when a PostgreSQL engine is constructed.

SQLite supports `aiosqlite>=0.22,<1`. The engine’s `timeout_ms` bounds the adapter’s initial wait for a physical connection and SQLite’s wait for a writer lock. It defaults to 5,000 milliseconds. If the native handle has already been created at the open deadline, the adapter allows up to one further second for handoff. Cleanup shares that same final window. An expired raw open raises `TimeoutError`. The store reports `storage-error` with the detail “The database connection is unavailable.” The adapter makes one attempt. Cancellation propagates to the caller, and an ordinary SQLite open failure retains the original driver exception in its cause chain.

The startup turn admits one SQLite worker bootstrap at a time in the process, whichever engine, event loop or thread opens it. CPython 3.11 lets only one thread install a trace function at a time (coverage installs one in every thread). A worker that overlaps another thread's installation dies before its target. A caller waiting for the turn suspends on its own event loop. The worker itself ends the turn when it enters its target, so native opens can overlap and the turn moves on while the caller's event loop is blocked. Time in the queue counts against the existing open timeout. A caller that is cancelled or expires in the queue gives up its place, or passes on a turn it was granted. A caller that is cancelled while its worker starts keeps the turn until the worker enters its target, until the caller's cleanup sees that the worker has died, or until the claim ends. A holder's claim ends at its own open deadline, even if its event loop never runs again. The next caller whose own deadline has not passed then gets the turn, without a release and without a further caller. A caller checks its claim directly before it starts its worker. If the claim has ended, it starts no worker and the open times out. An open that the garbage collector closes never waits for the turn's lock. If its worker had started, that worker ends the turn.

One engine can delay another in two cases, and the delay has a bound in both. A worker that never reaches its target holds the turn until the open deadline of its engine. A caller that has the turn but whose event loop does not run, so that its worker never starts, holds it until that caller's own open deadline. Other SQLite opens in the process wait meanwhile, and an open with a shorter timeout fails with `TimeoutError`.

The turn does not cover every overlap. A worker that was already starting when its claim ended can overlap the next worker. Threads started outside the turn can overlap a worker's start-up as well. These are the application's own threads and the event loop's executor threads, one of which the adapter's cleanup after a failed open can start. If the thread exits before reaching its target, the adapter raises `StorageWorkerUnavailable`. No native connection is admitted. At the [policy boundary](policy.md), a reader loss returns 503 (`storage-worker-unavailable`) and a writer loss returns the usual 403 refusal. A worker that reached its target and then stopped is still subject to the open and handoff deadlines.

## Cost of the startup turn

These local timings compare the turn per engine (`afc4a5e`) with the turn for the process on one Linux host with four processors, CPython 3.11.18, aiosqlite 0.22.1 and SQLAlchemy 2.1.9. Each side ran six times, alternating, on an otherwise idle host. Each cell gives the lowest and the highest of the six runs. A sample is the time one caller waits for a connection. The 99th percentile uses nearest rank without coverage and interpolation with coverage. Timing varies with host load.

| Schedule | Median before | Median after | 99th percentile before | 99th percentile after |
| --- | ---: | ---: | ---: | ---: |
| Sequential opens, 1,000 per run | 1.5 to 1.9 ms | 1.5 to 1.9 ms | 2.3 to 3.5 ms | 2.2 to 4.0 ms |
| Eight opens at once on one engine, 1,000 bursts per run | 8.6 to 9.8 ms | 8.8 to 9.6 ms | 12.8 to 19.6 ms | 12.6 to 19.5 ms |
| One open on each of fifty engines at once, 200 bursts per run | 42.1 to 44.6 ms | 38.5 to 42.9 ms | 58.8 to 82.1 ms | 113.0 to 123.9 ms |
| Fifty engines, coverage of threads only, 60 bursts per run | 178 to 210 ms | 175 to 196 ms | 296 to 506 ms | 331 to 400 ms |
| Fifty engines, coverage of threads and greenlets, 60 bursts per run | 227 to 255 ms | 231 to 249 ms | 356 to 473 ms | 416 to 482 ms |

Fifty engines at once without coverage pay for the turn at the 99th percentile. The other ranges overlap and show no difference. `python -m tools.measure_sqlite_open_cost` reproduces the first three rows. Each of its groups uses fresh pools and an existing file, keeps all connections open until the last caller has one, and excludes pool disposal and ten warm-up groups. `python -m tools.measure_sqlite_engine_burst` reproduces the rows with coverage. Its bursts create new engines, install the test network guard and have no warm-up, so compare those rows with each other only.

Each queued open looks again at the first deadline among the holder and the opens ahead of it, and each look goes through the queue, so the number of looks grows about in proportion to the queue length while the work of all looks together grows with its square: 500 opens queued behind a stalled holder, with deadlines 1 ms apart, went through 1.3 to 1.4 million queue entries in 0.5 to 0.7 s of CPU time, and the latest time-out came 30 to 140 ms late, depending on host load. Fifty engines at once, the largest burst measured above, is not a limit of the product.

## Handoff and cleanup

A handle refused at handoff is closed once on its creating thread, even if the caller’s event loop has closed. If the worker finishes before handoff, the adapter refuses its handle. Once handoff succeeds, the pool owns the connection, including subsequent SQLAlchemy setup. A native call that never returns cannot be interrupted. While the event loop can run, the adapter ends its wait for physical handoff within the configured timeout and the shared cleanup window. An incompatible driver raises `ConfigurationError` before open if it lacks a per-connection thread with a replaceable run method, a writable native connection slot, a synchronous stop method or an awaitable statement queue. Opening a new database can leave an empty file. A worker that finishes after its caller’s event loop has closed reports nothing, because nobody is left to receive the result. It closes its handle and ends. [Open deadline](https://github.com/FBAMBOO/eaief-product/issues/70#issuecomment-7618716553) · [Handoff decision](https://github.com/FBAMBOO/eaief-product/pull/72#issuecomment-7623968357)

## Closing a store

Close a store with `await store.dispose()`, or an engine without a store with `await dispose_engine(engine)`. Both close the pooled connections. On SQLite they also wait for the worker of every connection that was given up while its statement was running. A cancelled statement cannot be interrupted: its worker finishes it, closes the connection and ends. A write that had committed stays committed, and any other write is rolled back.

`dispose_seconds` bounds this wait. It is a setting of `SQLStore` next to `timeout_ms`, a positive finite number of seconds. `dispose_engine` takes it as its second argument. One budget covers one disposal, whatever the number of connections. Without a value the bound is the writer wait plus one second, because a cancelled statement can hold its worker for all of that wait: 6 seconds with the default `timeout_ms`, 31 seconds with 30,000. A store uses its own `timeout_ms`, and `dispose_engine` the one given to `database_engine`. On PostgreSQL the default of `dispose_engine` is 6 seconds. A value you give is used as it is, also a shorter one. A boolean, zero, a negative, an infinite or a non-numeric value raises `ConfigurationError`.

If the bound expires, `dispose` raises `StorageError` (`storage-error`) with the detail “The database connections did not close within the configured time.” Every pooled connection has then been given up and none returns to a pool. A SQLite statement that is still running ends later, committed or rolled back as above, and the error says nothing about which. Read the record again before you repeat a write. The process can exit while such a worker runs. A caller cancelled through an AnyIO scope or deadline, which is how the product cancels, still waits for the disposal, up to the bound. A task cancelled by asyncio’s own `cancel` or `wait_for` returns at once: connections not yet closed stay with the pool, and a second disposal closes them. A connection that is checked out stays with its holder and is not waited for.

Closing an engine is two bounds one after the other: the workers of the engine within `close_seconds`, then the disposal within `dispose_seconds`. The longest a shutdown can take is the sum of the two. When the workers pass `close_seconds` and the disposal then passes its bound, the host sees `storage-error`, and the earlier error is its context. `Engine.open` and the operator commands (`eaief migrate`, `eaief audit`) have no setting for the disposal and use 6 seconds. So do the built-in SQL source and the built-in SQL tool. A source that does not close in time is a failed read. A tool that does not close in time has an uncertain outcome, which reconciliation resolves. If the caller of the SQL tool, of an operator command or of `Engine.open` is cancelled and the disposal then passes its bound, the caller receives the cancellation, not the error of the disposal.

`AsyncEngine.dispose()` of SQLAlchemy still works. It has no bound and does not wait for the worker of a cancelled statement.

## Operating a database

With the database selected in the environment, run `eaief migrate upgrade` to apply the installed revisions, `eaief migrate current` to print the revision and `eaief migrate check` to compare the live schema with the adapter metadata. The initial revision is `0001`. The empty current revision prints a blank line. A pending revision or model difference makes `check` exit with status 1. Run migrations using the schema owner's connection. Run `eaief audit verify --tenant "$TENANT"` using the application connection. It prints the count on success or exits with status 1 and reports the first failing sequence. Commands work from an installed wheel in any directory.

## Transactions and revisions

The following function accepts the database path, clock, authenticated caller and initial prompt from its caller. The `transaction` context manager commits on success and rolls back on an exception. A failed mutation prevents the enclosing transaction from committing. `begin`, `commit` and `rollback` are also available for explicit lifetime management. Keep network operations outside a writer transaction except for the fenced dispatcher described below.

```python
from pathlib import Path

from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine, dispose_engine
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
        await dispose_engine(engine)
```

`repository(model)` accepts every registered v3 `Revision` type. `append(record, expected_revision)` inserts the next revision. A stale precondition raises `storage-conflict`. `get(ref)` reads one typed tenant/ID/revision identity. `history(identifier)` orders revisions by number, `list()` returns the latest revision of each identity in ID order and `count()` counts distinct identities. Physical revision rows are append-only in both databases. A missing or foreign reference raises `record-not-found`. An inconsistent canonical record raises `storage-integrity`. Registered payloads resolve against their exact tenant-local definition on each read and append. A store can also supply an explicit `PayloadRegistry` for definitions provisioned outside the registry service. [Type registry](type-registry.md)

SQLite uses WAL, foreign keys and `BEGIN IMMEDIATE` for writers. Its default busy timeout is 5000 milliseconds. Pass a different positive `timeout_ms` to both `database_engine` and `SQLStore` to select a different bound. A writer lock timeout raises the retryable `storage-busy` problem. [Closing a store](#closing-a-store) describes what happens to a statement that is still running. PostgreSQL writers acquire a transaction-scoped lock for the tenant. Ordinary readers share that tenant lock. Retrieval snapshots use PostgreSQL repeatable read or a SQLite WAL read transaction without taking the tenant writer lock. This serializes allocation of revisions, sequence numbers and request effects, including concurrent first inserts. Tenants can progress independently. A hash collision on a lock can add contention. All data access still compares explicit tenant identities.

Each `SQLStore` queues SQLite writers in arrival order at transaction start. The turn covers the wait for `BEGIN IMMEDIATE` and ends as soon as the transaction starts. Ordinary readers bypass the queue. The queue covers one store object only. SQLite arbitrates between stores and processes. The store counts queueing and reservation against the same writer timeout. If the deadline passes during a writer setup statement, the store finishes that statement and checks for cancellation before sending more SQL. If that deadline passes during a native busy wait, the store lets the busy handler finish and closes the connection before returning `StorageBusy`. Allow up to one further busy timeout plus connection and scheduling overhead. In a file-backed WAL test with a 600 ms timeout, the first blocked writer received the error 612 ms after calling the store. A separate 400 ms test allows a 250 ms scheduling margin for a cancellable start.

A PostgreSQL action claim uses a dedicated session for the duration of a transfer. The session leaves the ordinary transaction pool before the advisory lock is taken. Allow capacity for up to `claim_capacity` additional sessions per store (default 15), in addition to the engine pool and its overflow. Saturation raises `TargetClaimBusy` without starting another transfer. SQLite uses a file lock per target for this purpose. Neither mechanism keeps a store write transaction open during the transfer.

A revision repository can implement the optional `BulkReader` protocol in
`eaief.ports.storage`. Its `get_many` method takes a tuple of exact references
and returns a dictionary of visible records keyed by those references.
The SQL stores fetch up to 100 distinct keys per query. A missing entry
does not establish absence. Check the returned identity and use `get` for
each omitted or mismatched reference when the caller reaches it. A repository
that provides only `Repository` continues to work through single reads.

On PostgreSQL without current statistics, each batch can scan all of the
tenant's rows of that kind. The result is still correct. After a large load,
collect statistics with `ANALYZE revisions` to restore direct lookups.

A replacement engine still scans the tenant's action records before it
can establish that a validating analysis run has no conflicting action.
Batching reduces the number of queries. The number of rows still grows
with the tenant, including during the second read inside cancellation.

## Table design

| Table | Identity and stored data |
|---|---|
| `revisions` | Tenant, model, ID and revision form the primary key. The canonical wire bytes include authorship and dates. The v3 content digest, complete wire digest and primary state projection are checked before delivery. The projection uses the first available `state`, `status`, `lifecycle_status` or `disposition`. |
| `request_bindings` | Tenant, operation and key identify the command fingerprint and canonical response binding. The response contains the complete result reference and has its own integrity digest. |
| `leases` | Tenant, lease namespace, resource kind, ID and revision identify a holder, UTC expiry and monotonic fencing token. Release clears the holder and preserves the last fence. |
| `outbox` | Tenant, subject and sequence determine stream order. Event ID is unique within the tenant. Wire bytes, content and envelope digests and the delivery flag travel with each event. |
| `audit_entries` | Tenant and sequence identify an immutable canonical audit envelope and its chain digest. Each envelope carries the preceding chain digest. |
| `audit_heads` | One row per tenant records the terminal sequence and digest. Append updates both tables in the same transaction. |
| `transaction_scope` | The PostgreSQL migration owner's functions bind a full tenant name to a unique database transaction ID. A writer or ordinary reader prunes visible, finished markers for its tenant. A retrieval snapshot inserts only its own marker and rolls it back on exit. Concurrent live markers remain isolated. SQLite leaves this table empty. |

## PostgreSQL roles and isolation

Use a dedicated schema owned by the migration role. Set the application and migration connections' search paths to that schema. Restrict schema creation to the owner. The application role must be a non-owner without superuser, role creation, table truncation, `BYPASSRLS` or membership in the owner role. The migration revokes PostgreSQL's default `PUBLIC` execution privilege on both security-definer functions. The migration owner grants the application role the following privileges.

| Object | Application privileges |
|---|---|
| Dedicated schema | USAGE |
| `eaief_bind_tenant(text)`, `eaief_bind_tenant_snapshot(text)`, `eaief_current_tenant()` | EXECUTE |
| `revisions`, `audit_entries`, `request_bindings` | SELECT, INSERT |
| `outbox`, `audit_heads` | SELECT, INSERT, UPDATE |
| `leases` | SELECT, INSERT, UPDATE, DELETE |
| `transaction_scope`, `alembic_version` | Managed by the migration owner |

The port filters every statement by its authenticated tenant. PostgreSQL also enables and forces row-level security with predicates for both reads and writes. On beginning a transaction, the store binds the tenant through a parameterized call. The database sets `app.tenant` locally and records the initial tenant against the transaction ID. An absent, empty or subsequently changed setting cannot deliver a foreign record. A second binding in the same transaction conflicts. The raw-SQL control checks this through a non-owner role. The database receives the identity on the **first** bind from trusted application code. That code must authenticate the caller and derive the tenant itself. Keep the application connection and arbitrary SQL execution outside the end-user interface. The migration role and database administrator remain trusted.

Revision `0006` adds the PostgreSQL snapshot binder. On upgrade it inherits the existing binder’s owner and explicit execute grantees, including their grant options. Provision fresh application roles with the three function grants above. The fixed search path and forced tenant policies also apply to snapshot reads.

On both supported stores, the retrieval snapshot context owns rollback and connection release. Calling `commit()` or `rollback()` on its unit raises `StorageError` at the call. The caller can catch that error and continue reading the same view. Normal exit, exceptions and cancellation discard the snapshot. A PostgreSQL serialization failure during binding still allows one fresh preparation within the original plan deadline.

## Idempotency, events and leases

Open `unit.idempotency(operation)` and call `execute(command, effect)` in a writer transaction. `effect` returns a full `Ref` and should perform its database changes through that same unit. Repeat requests return the stored response. The fingerprint covers the entire wire command, operation, principal, roles, attributes, purpose and control mode. Transport request and trace IDs may change on replay. Reusing the key with a different request raises `storage-conflict`. Direct `lookup(key)` and `bind(entry)` support callers that already have a complete request fingerprint.

Append catalogued events with `unit.outbox()` in the same unit as the state change. Streams use increasing sequence numbers in commit order. `claim(holder, ttl_seconds)`, `read(claim)` and `acknowledge(claim)` operate on the oldest pending event in an available stream. `dispatch_one(store, context, sink, holder, ttl_seconds)` returns true after acknowledging one event and false if none is currently available. It first commits the lease, then checks the fence, publishes and records delivery under the tenant's writer lock. Use a bounded sink call. A slow sink delays other writes for that tenant. An interruption after publication can cause another delivery of the same event ID. Sinks must tolerate duplicates and acknowledge after accepting publication. Outbox fences use a dedicated namespace. A released or expired holder cannot acknowledge a later lease. Applications can use `unit.leases().acquire` and `release` for their own full resource identities, awaiting each unit accessor before calling its methods.

## Audit, blobs and conformance

Await `unit.audit()`, use `head()` to obtain the previous digest, then `append(record)` or `verify()`. The hash includes the tenant, sequence and complete wire audit record. Verification compares the independent head, detecting deletion of a suffix as well as a modified or reordered middle entry. An administrator who rewrites both the whole chain and its head can escape detection. External anchoring belongs to a later package.

Before starting the service, the operator calls `provision_blob_root(root)` from `eaief.adapters.storage.blobs` with the configured directory. It creates missing directories. On POSIX it flushes each parent that received an entry and confirms the root's own name by flushing its parent on every provisioning call. Repeating the operation is safe, including after a failed flush. Failures raise a path-free `storage-error` with the OS cause and leave any directories already created in place. Start serving only after provisioning succeeds.

`FileBlobStore(root).put(context, bytes)` returns a qualified SHA-256 address. `get(context, address)` verifies the bytes before delivery. Both require an existing directory and return a path-free `invalid-configuration` problem for a missing or non-directory root. The service needs only search permission on the parent. Tenant names are losslessly encoded below the root, and each tenant has its own copy. A writer flushes and closes a private file before claiming the address. Competing writers verify the winner's bytes.

On POSIX the filesystem must support hard links and directory `fsync`. Every successful put, including a duplicate, flushes the file's directory and every ancestor through the contents of the root itself. Provisioning establishes durability of the root's entry in its parent. These guarantees depend on the filesystem and storage device honoring the flushes. Windows flushes the file contents and uses a same-directory rename that preserves an existing name. Directory-entry durability after power loss is unverified on Windows.

If a directory flush fails, `put` returns a path-free `storage-error` and retains the OS cause internally. A complete blob may already be readable. Its name may still be lost on power failure. Wait for a successful put of the same bytes before committing a reference that needs durability. A cleanup failure also returns `storage-error`. If cleanup followed an integrity refusal, its cause chain retains that refusal and a subsequent read still verifies the winner. Read access never exposes a private staging file. Limits for filesystems without hard links, leftover staging files and maximum path length are tracked separately. [Issue #7](https://github.com/FBAMBOO/eaief-product/issues/7)

Plugin authors can run `store_kit.check_behaviour(store, StorageExample(...))` on two fresh tenant namespaces and `check_blobs(store, context, other, content)` on a fresh blob store. The test suite first uses an explicit pair of administrative and application test DSNs, `EAIEF_TEST_PG_ADMIN` and `EAIEF_TEST_PG_APP`. Otherwise, with the PostgreSQL extra installed, it tries a disposable Docker Compose server. Without a usable runtime it reports a skip. Hosted PostgreSQL jobs require execution and check the JUnit records for skipped or absent cases.

Revision `0002` adds `policy_bundles` and `security_state` with the same tenant binding and forced PostgreSQL row-level security. Grant the application role SELECT and INSERT on `policy_bundles` and SELECT, INSERT and UPDATE on `security_state`. The migration owner retains ownership. Existing audit bytes remain verifiable. [Policy authoring and enforcement](policy.md)

Third-party persistence adapters used by enforcement implement the `SecurityStore` capability. Its `begin` method returns a `SecurityUnit`, which adds `security()` to the existing unit of work. Its four operations store and resolve immutable bundle content and get and put tenant-local administrative bindings in the same transaction as revisions, audit and outbox records.

Revision `0003` adds tenant-scoped indexes for source settings and snapshots, ingestion runs and cursors, object heads, quarantine, type versions and migration records. The existing revision repository stores immutable aggregates, including their provenance. Grant the application role SELECT, INSERT and UPDATE on `source_settings`, `source_views`, `source_entries`, `source_pages`, `source_blobs`, `ingestion_runs`, `ingestion_cursors`, `object_heads`, `source_quarantine`, `type_versions` and `type_migrations`. The migration forces the same PostgreSQL tenant policy on each table.

A source snapshot header and the latest pointer live in `source_views`. Each `source_entries` row identifies a single record in one source and snapshot. An exact lookup has a fixed-size SHA-256 locator key and compares the original locator. Paging seeks in binary locator order. Each `source_pages` row holds the validators and continuation of one HTTP response. The built-in SQL blob store keeps one row of original bytes at each tenant and content address in `source_blobs`. An injected filesystem blob store uses the same addresses. A failed manifest transaction can leave an unreferenced blob. The preceding committed manifest stays readable.

Revision `0004` adds five tenant-scoped tables. Grant the PostgreSQL application role SELECT and INSERT on `catalogue_bindings` and `catalogue_records`. Grant SELECT, INSERT and UPDATE on `catalogue_positions`, `catalogue_evidence` and `catalogue_clock`. All five tables force tenant row-level security. The clock stores the last assigned recorded instant and the policy-audit sequence examined by the last writer. The records table retains governed entity keys, relations, identity rules and decisions, and conflict openings and decisions. Immutable aggregates and outbox notices use the existing revision repository and outbox. [Catalogue guide](catalogue.md)

Revision `0007` adds `budget_accounts` and `budget_reservations`. Grant the restricted PostgreSQL application role SELECT, INSERT and UPDATE on these two tables. Both force the existing tenant policy. Ledger revisions, request receipts, audit and outgoing events share the same tenant transaction as the projections.

Revision `0008` adds `context_packages` and `context_item_texts`. Grant the application role SELECT and INSERT on the manifest table and SELECT, INSERT and UPDATE on the item table. Both tables force the tenant policy. Manifests contain item metadata and digests. The item table holds the segment bytes and has tenant-local indexes for source-object and evidence dependencies.

Revision `0009` indexes task versions, package inputs and input observations in `context_reference_links`. Existing records are indexed during the upgrade. Existing SELECT and INSERT grants on the package table are copied to the new table. For a fresh installation, grant the application role SELECT and INSERT on the index table. Its tenant policy also applies to the migration owner after the upgrade.

Complete any writes from the previous application version before this migration. Resume writes with the upgraded application, which records each reference in the same transaction as its parent or child record.

Revision `0011` adds the immutable `action_links` index for governed revisions and the `action_recovery` projection. On a fresh PostgreSQL installation, grant the application role SELECT and INSERT on `action_links`, and SELECT, INSERT and UPDATE on `action_recovery`. On upgrade the migration copies these privileges from `delivery_decisions` and `leases`, respectively. Both tables use forced tenant row-level security. A unique tenant and compensation claim prevents two executions from holding the same claim.

## Local workflow recovery

A workflow store must implement `supports_due_pages()` and return `True`
only when each transaction provides `WorkflowData.due_page()` with tenant-local
`(due, run)` ordering, an exclusive lower key, an inclusive upper key and a page limit.

Revision `0012` adds `workflow_steps` for immutable checkpoint positions and
`workflow_work` for the run head and next due time. On PostgreSQL grant SELECT
and INSERT on both tables and UPDATE on `workflow_work`. Both tables enforce
tenant isolation. Recovery scans only the tenants in the host's tuple of
authenticated coordinator contexts. A due run outside that tuple stays due
until the host is configured for its tenant.
