# WP-09 investigations

## Concurrent reservations and release

Trigger: concurrent callers request more of a shared dimension than it can admit. Expected: every grant fits every configured level at commit, including a tenant shared by different tasks. Raw legacy observation: the profile wallet commits its caller’s connection, settles without checking the updated row count and rebuilds usage from a local object. The older step ledger checks every needed unit before writing and uses integer accounting. Neither implementation supplies the required three-level, two-back-end behaviour.

Two searches preceded implementation.

- At reservation, the search terms were `SQLite BEGIN IMMEDIATE second writer lock3.test` and `SQLite btreeBeginTrans wrflag`. SQLite 3.49.1 acquires the writer lock before a mutable read. Its second connection can still read and cannot write until the writer ends. This serializes all writers on the database. Keep transactions short and keep provider I/O outside. [Implementation](https://github.com/sqlite/sqlite/blob/version-3.49.1/src/btree.c) · [two-connection controls](https://github.com/sqlite/sqlite/blob/version-3.49.1/test/lock3.test).
- At containment, the search terms were `PostgreSQL advisory transaction lock competing update` and `pg_advisory_xact_lock release regression`. PostgreSQL 17.4 takes an exclusive transaction-owned lock. The regression checks transaction locks survive a session-level unlock and end with the transaction. Every writer must participate and choose the same key. Two tenant keys with a hash collision may serialize unnecessarily. [Implementation](https://github.com/postgres/postgres/blob/REL_17_4/src/backend/utils/adt/lockfuncs.c) · [regression](https://github.com/postgres/postgres/blob/REL_17_4/src/test/regress/sql/advisory_lock.sql).

Adopt the existing SQLStore tenant writer. SQLite uses BEGIN IMMEDIATE and PostgreSQL takes the tenant transaction advisory lock before reading mutable state. Deduct or release every account and persist revisions, request outcome, audit and outbox within that writer. Keep the legacy pre-call bound, the independent check of all dimensions and durable receipts. Replace the local wallet, implicit commit, unchecked update, capped settlement and indefinite unknown hold with checked revisions, observed spend and explicit expiry. No runtime loading, legacy identifiers, platform selection or digest pins enter the services.

## Stress-fixture refusal

Trigger: each competing SQLite client opened a default driver connection while the store expected a 35-second writer timeout. At connection admission the effective timeout was 5 seconds. Expected: the configured wait is verified and the participant reaches admission. Observed: a configuration error at the reader; policy delivered a refusal before any grant. The first cross-back-end stress run returned 8 failures (SQLite) and 8 passes (PostgreSQL).

- Point of failure: the searches `sqlite3 connect timeout sqlite3_busy_timeout` and `test_dbapi connection timeout competing writes` lead to CPython 3.13.2. The driver installs its per-connection timeout during open; the regression uses separate connections. That does not configure an EAIEF store independently constructed with another value. [Connection code](https://github.com/python/cpython/blob/v3.13.2/Modules/_sqlite/connection.c) · [tests](https://github.com/python/cpython/blob/v3.13.2/Lib/test/test_sqlite3/test_dbapi.py).
- Containment: the searches `SQLite PragTyp_BUSY_TIMEOUT busy.test BEGIN IMMEDIATE` and `lock3 second connection` lead to SQLite 3.49.1. The pragma reads the actual native timeout. Competing writes either wait or return busy. Neither permits pretending that a mismatched wait succeeded. [Pragma](https://github.com/sqlite/sqlite/blob/version-3.49.1/src/pragma.c) · [busy tests](https://github.com/sqlite/sqlite/blob/version-3.49.1/test/busy.test).
- Correction: give every SQLite entrant the ordinary EAIEF connection factory with the same value passed to its store. Preserve the store's configuration check. The original one-task seed 3101 then reported 50 physical connections, 11 grants, 39 refusals and 11 held; the durable reservation IDs matched the delivered grants. PostgreSQL continued to use independently checked-out backend PIDs.

## Integration and contract controls

- A real embedding control initially omitted the configured adapter name and dimension. Raw outcome: the constructor raised `TypeError` on both back ends; the embed method received no call. The paired searches examined the dataclass and the existing port-registration and vector conformance tests on base `5b651a9`. The adapter validates both inputs; registration supplies both. The control now supplies the English synthetic name and its dimension. The real WP-07 plan returns an empty retrieval result, and the admitted embedding returns one vector. [Constructor](https://github.com/FBAMBOO/eaief-product/blob/5b651a92325ec8f2a93f92b3c0e3f00f8d0ede16/src/eaief/adapters/index/embedding.py) · [port controls](https://github.com/FBAMBOO/eaief-product/blob/5b651a92325ec8f2a93f92b3c0e3f00f8d0ede16/tests/contract/test_retrieval_vectors.py).
- Strict analysis initially inferred a one-element tuple and a general string in the WP-08 usage conversion. Raw result: two type errors. The conversion must accept either the reported total or both component counts and preserve an actual/estimated label. Searches for `mypy visit_tuple_type variable tuple length` and `mypy literal assignment context` identified the subtype implementation and separate tuple/literal controls in mypy 1.15.0. Explicit homogeneous tuple and basis annotations express the two supported inputs. No cast or ignored diagnostic was added. The strict gate passed and the actual scripted stream delivered the estimated five-token settlement. [Implementation](https://github.com/python/mypy/blob/v1.15.0/mypy/subtypes.py) · [tuple tests](https://github.com/python/mypy/blob/v1.15.0/test-data/unit/check-tuples.test) · [literal tests](https://github.com/python/mypy/blob/v1.15.0/test-data/unit/check-literal.test).
- The published contract bundle and its generator must be from the same candidate. An exploratory pytest process had imported an earlier model while the bundle was regenerated. Its drift and CLI export checks failed. A fresh process ran all 61 domain-contract cases on the regenerated bundle, including the deliberate incompatible-schema control. The durable compatibility comparison uses the actual parent bundle. The earlier mixed-tree run is excluded from checkpoint evidence.

## Enrichment research for the later implementation

These searches preceded implementation of the loop.

- Point of expansion: `generic_bfs_edges seen depth_limit`. NetworkX 3.4.2 admits each unseen node once and stops expanding at the specified depth. Its bounded traversal test distinguishes the last eligible level from the next one. Our keys will describe the retrieval inputs and visible generation; revisiting a changed generation can be legitimate. [Implementation](https://github.com/networkx/networkx/blob/networkx-3.4.2/networkx/algorithms/traversal/breadth_first_search.py) · [tests](https://github.com/networkx/networkx/blob/networkx-3.4.2/networkx/algorithms/traversal/tests/test_bfs.py).
- Point of termination: `graphlib is_active ready done CycleError`. CPython 3.13.2 tracks returned, outstanding and completed work. Its tests permit independently reachable work even when another component has a cycle. Retrieval progress also depends on evidence and gaps, so a visited set alone cannot select the stop reason. [Implementation](https://github.com/python/cpython/blob/v3.13.2/Lib/graphlib.py) · [tests](https://github.com/python/cpython/blob/v3.13.2/Lib/test/test_graphlib.py).

## Ledger mutation and restoration

Both back ends used the same unmodified pytest cases and independent history oracle. Each temporary source tree changed one behaviour. The raw column describes the faulty result; the last column describes the delivered behaviour in the restored controls. Separate Python processes imported each candidate. The union of control cases passed 28/28 before mutation (48.68 s) and 28/28 after restoring the source (43.93 s).

| Temporary change | Raw mutant result | Failing cases | Restored result |
| --- | --- | ---: | --- |
| Read and check capacity in a separate transaction, then publish without rechecking | All 50 obtained a hold against capacity 11 on both databases | 2 | 11 granted, 39 refused |
| Remove tenant accounts from admission | The tenant restriction or tenant receipt was missing | 6 | Every configured level checked and charged |
| Run release again for already-expired reservations | Concurrent expirers appended extra expired revisions | 6 | One release, including under competition |
| Return the expired receipt instead of booking late usage | A completed call retained its expired receipt and its spend was missing | 4 | Late spend and any resulting overrun persisted |
| Charge zero when observation basis is unknown | The booked balance was zero | 2 | The whole upper bound was booked with unknown basis |
| Cap the charge at the upper bound | The overrun and the excess spend disappeared | 2 | Bound 3, observed 5, booked 5, later reserve refused |
| Rebook a matching terminal observation on a new request | Another settlement revision and booking appeared | 8 | Same receipt and balance, conflicting observation refused |
| Invoke the adapter after admission refused | All three fail-on-entry controls were reached on each database | 6 | No call on refusal; a valid call saw its grant from another connection |

The mutation for the split check moved the numeric capacity comparison into a separate read transaction in the public reservation path. All other mutations changed the matching predicate or transition in the ledger. No row-count guard, test timeout or database guard was relaxed to expose the split-check defect.
