# WP-03 investigation record

These observations use English synthetic records. The test source contains the reproductions and controls. The pull request records the final commands and independent review status.

## Acceptance-case collection

On base `53839ca`, the digest module supplied `ac("WP02-A1")` through a module mark. Its four test functions expanded into 482 collected cases without a case ID. The original collector accepted them. With the new collector installed against the original tests, collection exited 4 and named all 482 missing markers. Adding a case at each function produced a successful collection. Separate subprocess controls reject each direction of an incomplete pair and admit both an inherited pair and an ordinary unmarked test.

At the source, pytest obtains marks from the item and its parents. At containment, the collection hook can inspect items before selection removes them. Pytest validates known marker names but leaves application-specific pairings to the suite. The repository check uses both mechanisms. [pytest 8.4.2 node lookup](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/nodes.py) · [collection and selection](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/mark/__init__.py) · [marker tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_mark.py)

## Dependency admission

The existing gate reported `aiosqlite 0.22.1: Unclassified` and `greenlet 3.5.6: MIT AND PSF-2.0` as requiring review. The expected outcome was admission of verified permissive terms and refusal whenever a required conjunct was unapproved. The aiosqlite wheel contains the MIT text. Its project metadata references a licence file. Greenlet distributes separate MIT and PSF terms for different files. The inventory now records the reviewed aiosqlite release and the complete greenlet expression. Controls exercise both operand orders, a permitted conjunction, the Python licence spelling and a near-match that must stop. The existing exception ledger did not change. [aiosqlite v0.22.1 metadata](https://github.com/omnilib/aiosqlite/blob/v0.22.1/pyproject.toml) · [licence](https://github.com/omnilib/aiosqlite/blob/v0.22.1/LICENSE) · [greenlet 3.5.6 terms](https://github.com/python-greenlet/greenlet/blob/3.5.6/LICENSE)

At the containment point, PyPA normalizes recognized SPDX expressions and tests how distributions carry them in metadata. The project gate separately decides which terms it permits. It continues to reject unreviewed syntax. A resolver dry run found wheels for all seven additions on Linux x86-64, macOS ARM64 and Windows x86-64 for each CPython minor from 3.11 to 3.15. [packaging 25.0 normalization](https://github.com/pypa/packaging/blob/25.0/src/packaging/licenses/__init__.py) · [metadata tests](https://github.com/pypa/packaging/blob/25.0/tests/test_metadata.py)

## Canonical records and identity

A controlled disk-input experiment retained the raw wire and public result separately. Both rows had tenant `workshop`, revision 1 and the supplied domain digest `sha256:d40e31625ba94a43b39bad315982c06a3494f6f58b3ae3ba5f8c90c0ef35d165`.

| Input | Raw stored result | Public result |
|---|---|---|
| Intact prompt, ID ending in 0001 | `text = "Reviewed reading"` | The repository returned the same complete wire record, including the ID and digest. |
| Edited prompt, ID ending in 0002 | `text = "Changed reading"` with the original digest | `urn:eaief:problem:storage-integrity`, status 500. The public result contained no record. |

On input, the adapter validates and serializes the complete v3 envelope, including the authoritative registry where required. On delivery it reconstructs the typed record, compares the canonical bytes, verifies the envelope checksum and compares the indexed fields. Controls also cover altered authorship, missing digest, incorrect state and a mismatching digest column. The v3 content hash deliberately excludes identity and authorship. Its value alone could not detect an author change. The independent reference-kind check also pins the v3 `fbk` prefix and distinguishes a `feedback` reference from an unrelated kind. [Pydantic v2.11.7 JSON entry point](https://github.com/pydantic/pydantic/blob/v2.11.7/pydantic/main.py) · [strict validation controls](https://github.com/pydantic/pydantic/blob/v2.11.7/tests/test_main.py) · [v3 digest contract](../user/domain-contracts.md)

The database withholds edits at a second boundary. SQLite's replacement behavior called for a separate insert guard as well as update and delete triggers. PostgreSQL uses immutable-row triggers, restricted roles and both halves of its row-security policy. The application-role tests exercise every tenant table. Comparing the transaction's protected initial identity with the current setting closes mid-transaction rebinding. Authenticating the initial caller remains an application responsibility. [SQLite 3.50.4 trigger implementation](https://github.com/sqlite/sqlite/blob/version-3.50.4/src/trigger.c) · [trigger tests](https://github.com/sqlite/sqlite/blob/version-3.50.4/test/trigger1.test) · [PostgreSQL 14 row-security rewriting](https://github.com/postgres/postgres/blob/REL_14_0/src/backend/rewrite/rowsecurity.c) · [role and forced-policy tests](https://github.com/postgres/postgres/blob/REL_14_0/src/test/regress/sql/rowsecurity.sql)

## Fenced delivery

Inspection of the first implementation showed that application resource leases and delivery leases shared a namespace and the final stream lookup compared only the subject ID. The expected authority is a live delivery fence for the full stream identity and current event sequence. The change gives delivery a dedicated lease namespace and verifies the resource kind, revision, tenant, holder, fence, expiry, event ID and sequence. A valid general-purpose lease on the same subject is refused. A real stream claim delivers the intact event. A changed sequence, expired fence or edited envelope is withheld. The crash control records the first event twice followed by the remaining events in their original order.

Kubernetes addresses leases by namespace and name. The etcd mutex guards ownership by comparing the creation revision of its exact key. These approaches supplied the two independent checks. Neither implements a SQL outbox or makes an external sink atomic with a database commit. Debezium's outbox router and tests show an aggregate key for ordered routing. Here a database sequence and a fenced head provide order without a broker. [client-go v0.32.0 lease](https://github.com/kubernetes/client-go/blob/v0.32.0/tools/leaderelection/resourcelock/leaselock.go) · [election tests](https://github.com/kubernetes/client-go/blob/v0.32.0/tools/leaderelection/leaderelection_test.go) · [etcd v3.5.17 mutex](https://github.com/etcd-io/etcd/blob/v3.5.17/client/v3/concurrency/mutex.go) · [expiry tests](https://github.com/etcd-io/etcd/blob/v3.5.17/tests/integration/clientv3/concurrency/mutex_test.go) · [Debezium v3.2.0.Final router](https://github.com/debezium/debezium/blob/v3.2.0.Final/debezium-core/src/main/java/io/debezium/transforms/outbox/EventRouterDelegate.java) · [router tests](https://github.com/debezium/debezium/blob/v3.2.0.Final/debezium-core/src/test/java/io/debezium/transforms/outbox/EventRouterTest.java)

## Verification defects

| Trigger and expected behavior | Raw observation | Correction and control |
|---|---|---|
| Every new storage error should have an exact RFC 9457 mapping | The first combined run had 898 passes and one failure in the subclass-inventory check. Five storage problem classes were missing from its expected table. | Added all five expected URNs, statuses and titles. The recursive coverage of subclasses and the public rendering controls both pass. |
| Migration code executes inside SQLAlchemy greenlets and needs to count towards PostgreSQL coverage | The initial report credited 8 of 19 statements in the PostgreSQL migration module even though independently inspected database policies existed. | Enabled coverage.py's greenlet and thread tracking. Both PostgreSQL modules reached 100% in a focused run using the normal product source. Thresholds and omission lists stayed intact. |
| An exploratory coverage command selected a deeply nested adapter module as its import source | Two setup errors, `TypeError: 'InternalTraversal' object is not callable`. The same two SQL tests passed without that source override. | Measure from the distribution root and apply the file pattern at report time. Both tests then passed with tracing and both PostgreSQL modules measured 100%. |
| The local Python 3.15 interpreter must smoke-test the installed wheel outside the source checkout | A copied relocatable executable failed in `ensurepip` with `No module named 'encodings'`. A fresh symlinked environment bootstrapped successfully using the same interpreter and constraints. | Matched the standard venv CLI's platform choice, symlinks on POSIX and copies on Windows. The installed wheel ran upgrade and check without the PostgreSQL or development extras. |
| Configuration and report controls must exercise the actual public boundaries | Strict typing caught the heterogeneous server-version tuple and JSON-role collection types. Ruff identified misplaced imports and a captured loop variable. The first report-check test could not import an unpackaged top-level `tools` module. | Check the numeric major, including rejection of unknown versions and acceptance of later majors. Construct a JSON role list, correct the imports and fixture scope, and load the repository checker by file as the existing contract tests do. |

For public errors, Starlette carries status and detail at the source and exercises the rendered response at the boundary. EAIEF uses its own kernel URNs. SQLAlchemy's PostgreSQL dialect and version parsing tests show why the major must be checked independently of nonnumeric suffixes. [Starlette 0.48.0 exceptions](https://github.com/encode/starlette/blob/0.48.0/starlette/exceptions.py) · [response tests](https://github.com/encode/starlette/blob/0.48.0/tests/test_exceptions.py) · [SQLAlchemy 2.1.9 dialect](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/lib/sqlalchemy/dialects/postgresql/base.py) · [version tests](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/test/dialect/postgresql/test_dialect.py)

For tracing, coverage.py selects the active greenlet and independently compares the measured result with the configured floor. Its source discovery can resolve modules before normal test imports. The collection fixture uses pytest's importlib mode, which leaves arbitrary top-level script directories outside the import path. [coverage.py 7.11.0 collector](https://github.com/nedbat/coveragepy/blob/7.11.0/coverage/collector.py) · [concurrency tests](https://github.com/nedbat/coveragepy/blob/7.11.0/tests/test_concurrency.py) · [threshold implementation](https://github.com/nedbat/coveragepy/blob/7.11.0/coverage/results.py) · [pytest 8.4.2 import modes](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/pathlib.py) · [import tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_pathlib.py)

For the wheel, CPython's environment builder controls executable placement, then invokes the new interpreter to bootstrap pip. A successful bootstrap alone cannot prove that migrations shipped, so the installed command checks the new database and wheel members separately. [CPython 3.15 venv](https://github.com/python/cpython/blob/v3.15.0/Lib/venv/__init__.py) · [venv tests](https://github.com/python/cpython/blob/v3.15.0/Lib/test/test_venv.py) · [ensurepip](https://github.com/python/cpython/blob/v3.15.0/Lib/ensurepip/__init__.py) · [ensurepip tests](https://github.com/python/cpython/blob/v3.15.0/Lib/test/test_ensurepip.py)

## R1. Concurrent Windows blob publication

On December 2, 2026, twelve identical puts for one tenant should have returned one address twelve times. On `547a58b`, hosted Windows 3.11 returned a storage problem to one writer. Its job finished with 1 failure, 886 passes and 44 optional PostgreSQL skips. Four other Windows test jobs passed. The old exception handler discarded the OS cause, so the historical log cannot identify the failing call or Windows error number. [Failed job](https://github.com/FBAMBOO/eaief-product/actions/runs/46794082046/job/143163679929) · [Architect ruling](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7332839119)

The code checked for a file, staged bytes and unconditionally replaced the destination. A rival could publish between the check and the replacement. The recovery read and ordinary reads could also encounter a Windows sharing violation. Two searches addressed the competing write and the independent decision to return bytes.

| Investigation | Source and tests | Technique and limit |
|---|---|---|
| Publish the correct file directly | [python-atomicwrites 1.4.1 publication](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/atomicwrites/__init__.py) and [simultaneous creation tests](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/tests/test_atomicwrites.py) | A same-filesystem hard link on POSIX or a Windows move without replacement preserves the first name. Its collision test preserves different pre-existing content. EAIEF must also verify that the winner satisfies the put. |
| Read the visible name while a rename handle is still open | [CPython v3.11.14 rename implementation](https://github.com/python/cpython/blob/v3.11.14/Modules/posixmodule.c), [Windows file API wrapper](https://github.com/python/cpython/blob/v3.11.14/Modules/_winapi.c) and [Microsoft's explanation of rename handles](https://devblogs.microsoft.com/oldnewthing/20211022-00/?p=105822) | The new name may be visible while Windows still holds DELETE access. Opening with delete sharing accommodates that handle. The caller gets read access only. This does not override an external process that explicitly denies reading. |
| Withhold incorrect content and serve an intact file | [npm/cacache v19.0.1 reader](https://github.com/npm/cacache/blob/v19.0.1/lib/content/read.js) and [checksum and valid-read tests](https://github.com/npm/cacache/blob/v19.0.1/test/content/read.js) | Verify bytes before returning them. EAIEF also compares a competing winner byte-for-byte on put. The upstream storage format and path-bearing error messages do not apply here. |

EAIEF flushes and closes a private file before claiming the final name. A losing publisher verifies the winner once. Other filesystem failures retain their OS cause. Retrying a replacement would still allow it to overwrite different bytes installed after the first lookup. Its success would depend on the duration of another handle. The selected primitives arbitrate between processes and need no retry or process-local lock.

### Differential results

The same ten tests ran on Linux against the baseline product in a detached checkout and the repaired product. Only test files were overlaid on the baseline. Its source import was checked. The baseline had seven failures and three passes. The repair passed all ten.

| Trigger | Raw filesystem or driver observation | Delivered result on the baseline | Delivered result after repair |
|---|---|---|---|
| Pause a staged writer, allow a second writer to publish intact bytes, then inject sharing violations on replacement and overlapping ordinary reads | The complete winner was visible. Each of the three interleavings was held by events at the publication call. | The first put, the existing-file put and the get each failed in their respective case. | Both put paths returned the same address, get returned the original bytes, and the winner retained its file identity. |
| Insert `Edited observation.` under the address of `An intact English observation.` after staging | The baseline replaced the edited bytes. The repair left them in place and removed its private file. | Put returned the address and get returned the replacement. | Put and get each returned `storage-integrity` with no bytes. Another tenant's intact copy was delivered. |
| Interrupt publication with a path-bearing `PermissionError` | Before interruption the private file was complete and the final name absent. Both versions left zero files in that tenant. The repair retained errno 13 internally. | Generic storage problem with no cause. | Path-free `storage-error`, followed by `record-not-found` on get. A fresh put and get returned the address and the exact input. |
| Open a missing blob or a SQLite database below an ordinary file | The repair retained `FileNotFoundError` and the driver's `SQLITE_CANTOPEN`. | Both explicit causes were absent. | Stable, path-free problems. After repairing the input, get, migration upgrade and schema check succeeded. |

The intact control address was `sha256:5f3804a6f8953cf88cf58881c9379ea9af41aac980dd53941aa92f99b98496ed`. The [historical observations below](#historical-raw-observations-and-delivered-outcomes) include the raw bytes and causes alongside the separately recorded public results. The original twelve-publisher case is unchanged. Two freshly spawned interpreters also rendezvous after flushing and each must read the same complete file. The native handle control on Windows holds DELETE access, observes error 32 on an incompatible open, then calls both public methods. Linux exercised its native POSIX control and the injected Windows schedules. Native Windows execution belongs to hosted CI. [Regression tests](../../tests/integration/test_storage_blob_publication.py)

### Storage and wheel sweep

SQLite verifies WAL and the configured writer timeout. Extended BUSY and LOCKED codes map to `storage-busy`. The remaining driver failures, transaction-close failures, migration checks and blob read/write/cleanup failures keep the private cause behind a public problem. A separate installed CLI process returned exit 1 and only the redacted JSON for an unopenable database. SQLite fixtures dispose of their engines before temporary-directory removal. Wheel smoke invokes upgrade and check as separate checked processes and propagates failures. The sweep found no second EAIEF path that accepted a failed filesystem write as success. [SQLAlchemy 2.1.9 original driver errors](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/lib/sqlalchemy/exc.py) · [driver error tests](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/test/engine/test_execute.py) · [wheel smoke](../../tools/smoke_wheel.py)

A focused Linux storage run also emitted one worker-thread warning after SQLite refused a connection. In aiosqlite 0.22.1 the failed-open path enqueues its worker stop and re-raises before the stop notification has completed. If a one-shot loop closes first, its worker can report `Event loop is closed`. The database operation still failed and the public problem remained redacted. The full suites and a separate CLI invocation completed without this warning. This observation triggered R3. R7 bounded the wait and R9 covered caller cancellation. [aiosqlite v0.22.1 worker and stop](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py) · [failed-open and shutdown tests](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/tests/smoke.py) · [CPython v3.12.12 loop closure](https://github.com/python/cpython/blob/v3.12.12/Lib/asyncio/base_events.py)

The first spawned control failed before reaching storage because a child could not import the test worker under pytest's importlib mode. The test now places the checkout on its own import path before spawning. Each child must reach the barrier, return the address and read verified bytes. The positive control also ran under the ordinary pytest executable. [CPython v3.12.12 spawn preparation](https://github.com/python/cpython/blob/v3.12.12/Lib/multiprocessing/spawn.py) · [spawn path tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/_test_multiprocessing.py) · [pytest 8.4.2 temporary path changes](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/monkeypatch.py) · [restoration tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_monkeypatch.py)

## R3. A failed SQLite open outlived its event loop

On December 2, 2026 the PostgreSQL 14 / Python 3.11 job on `2d28399` recorded 939 passes and one unhandled-thread warning. The SQLite test put a database below an ordinary file. Migration should have exited 1 with only its redacted problem. The operator received that problem, but aiosqlite tried to notify an already closed loop and its worker raised `RuntimeError: Event loop is closed`. The run's 26 successful job conclusions therefore did not establish clean shutdown. [Hosted traceback](https://github.com/FBAMBOO/eaief-product/actions/runs/46797984303/job/143176737114) · [Cycle 1 decision](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7333655460)

**Failure investigation.** The driver posts the native open error to its caller, then queues a stop. Its failed-open coroutine re-raises before the worker delivers the stop notification. Calling `close()` on that empty connection returns immediately. The driver tests check delivery of the open error and the stopped flag. Neither proves that the last callback precedes loop closure. PyPI and the project's tags both listed 0.22.1 as the newest release on December 2. Its worker code still contains this ordering. A version change, another stop request or a delay would not establish ownership of the pending notification. [aiosqlite v0.22.1 implementation](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py) · [connection-error and shutdown tests](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/tests/smoke.py) · [published versions](https://pypi.org/project/aiosqlite/#history)

**Containment investigation.** SQLAlchemy supplies the dialect's native arguments to its per-engine connection hook. CPython's SQLite entry point calls the supplied connection factory on the opening thread. EAIEF uses these hooks to identify the exact worker for each physical open. On failure it yields the event loop while joining that worker, then propagates the original error. The ordinary dialect still owns parameters, pooling and successful connections. A CLI-only fix would miss other users of the same engine. Checking paths in advance would leave SQLite open errors and changes between the check and open uncovered. [SQLAlchemy 2.1.9 connection hooks](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/lib/sqlalchemy/engine/events.py) · [dialect event tests](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_9/test/engine/test_execute.py) · [CPython v3.12.12 SQLite factory](https://github.com/python/cpython/blob/v3.12.12/Modules/_sqlite/module.c) · [factory tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/test_sqlite3/test_factory.py)

| Control | Raw observation | Delivered result |
|---|---|---|
| Hold the real worker's final notification until its owner joins it or the loop closes | On the baseline the worker saw a closed loop and raised in all four schedules. On the repair it saw an open loop, completed the notification and terminated before closure. Events control the ordering. | Migration CLI, audit CLI, direct operator and store begin all returned the stable storage problem. Independent CLI processes emitted just the JSON problem and exited 1. With an openable file, upgrade returned `0001 (head)` and check reported no pending operations. |
| Run a dying thread, a broken finalizer and a healthy worker with the repository's pytest configuration | The baseline child run exited 0 with three passes and two warnings. The repaired child exited 1 with two failures and one pass. | The parent control requires both failures and the healthy pass. Every matrix pytest invocation uses the same two error filters. |

The existing unopenable-file test still verifies the original SQLite driver code. Pytest's thread and unraisable plugins turn exceptions into separate warning categories. Each needs its own gate, and a process must finish its workers for pytest to observe them. [pytest 8.4.2 thread handling](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/threadexception.py) · [thread tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_threadexception.py) · [unraisable tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_unraisableexception.py) · [EAIEF schedules](../../tests/integration/test_storage_worker.py)

## R4. Durability of a published name

On the baseline a POSIX put returned its address after flushing only the staged file. An injected fault on the destination-directory flush never fired because that flush was absent. A transaction could commit a reference before the filesystem persisted the name. The repair synchronizes new root entries, the directory containing the published file, and its tenant ancestors. A writer accepting an existing file repeats those barriers, including after a competing or previously failed publication. [python-atomicwrites 1.4.1 directory syncing](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/atomicwrites/__init__.py) · [collision and rollback tests](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/tests/test_atomicwrites.py)

The containment search compared SQLite's Unix directory-sync policy and its I/O fault tests. SQLite permits some directory sync errors in its journaling implementation. A successful EAIEF put promises a usable address, so a failed required barrier must reach its caller. With injected errno 5 the existing bytes were readable, but two successive puts returned a path-free `storage-error` with the original cause. Restoring the barrier let a fresh put return the address and get deliver the original bytes. Failing the root-creation flush withheld the name before staging. Removing just the destination-directory flush produced two failures and four passes in the six durability and cleanup controls. These are syscall and fault-injection observations. Hardware power loss and Windows directory-entry durability were not tested. [SQLite 3.50.4 Unix sync handling](https://github.com/sqlite/sqlite/blob/version-3.50.4/src/os_unix.c) · [I/O fault tests](https://github.com/sqlite/sqlite/blob/version-3.50.4/test/ioerr.test) · [EAIEF controls](../../tests/integration/test_storage_blob_durability.py)

**R2 cleanup result.** Both intact and edited competing files were preserved when unlink of a private file raised `PermissionError`. The caller received `storage-error` with a path-free publication detail. In the edited case the internal chain was `StorageError → PermissionError`, with the preceding `StorageIntegrity` on the permission error's context. A subsequent get refused the edited bytes, while the intact winner and an independent tenant's positive control were delivered. These two controls also passed against the R1 head. Private-file collection, unsupported hard links and path lengths remain tracked in [issue #7](https://github.com/FBAMBOO/eaief-product/issues/7).

## R5. Explicit execution grants on tenant functions

Before the change, both security-definer functions inherited PostgreSQL's default PUBLIC EXECUTE. On local PostgreSQL 18.6 the raw ACL triples for PUBLIC, explicit application grant and effective application execution were `(true, false, true)` for both. Removing a direct application grant still allowed both calls. The unreleased initial migration now revokes PUBLIC execution in its creation transaction. The fixture and operator guide grant both function signatures to the restricted application role. PostgreSQL's ACL defaults and privilege tests show why a positive call alone cannot establish the source of the privilege. [PostgreSQL 14 ACL defaults](https://github.com/postgres/postgres/blob/REL_14_0/src/backend/utils/adt/acl.c) · [grant and revoke tests](https://github.com/postgres/postgres/blob/REL_14_0/src/test/regress/sql/privileges.sql)

The repaired catalogue returned `(false, true, true)` for both functions. With schema usage and table grants intact, withdrawing only the individual function grant produced SQLSTATE `42501` for each call. After regrant, the application bound and read `Library`. The hosted evidence checker requires these catalogue and execution tests plus an installed `eaief migrate check` against the fresh PostgreSQL schema. Both revisions’ [historical observations and public results](#historical-raw-observations-and-delivered-outcomes) are included below. Independent delta review remains with the Architect. [PostgreSQL controls](../../tests/security/test_storage_isolation.py) · [installed migration control](../../tests/integration/test_storage_migrations.py)

## R6. Writes below a search-only parent

This section records the design tested at `2e61663`. R8 moves creation and recovery of the root to an explicit provisioning operation.

On December 2, 2026 the Architect reproduced a refused put on `d162d39` under an existing root. A POSIX account can traverse its parent with mode `0311`, but cannot open it for reading. Two consecutive writes under the root should succeed through the same account. The second raised `storage-error` when the adapter opened the parent to flush a directory entry it had not created. The first blob remained readable. [Decision and trigger](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7334263479)

**Failure investigation.** Go's `MkdirAll` stops at an existing directory, recurses for missing ancestors, and checks for a competing directory after an unsuccessful mkdir. Its tests cover an existing path and a blocking ordinary file. It has no persistence barrier. EAIEF now uses exclusive mkdir to identify which caller created each entry and flushes that entry's parent only for the creator. [golang/go, go1.25.0 implementation](https://github.com/golang/go/blob/go1.25.0/src/os/path.go) · [mkdir tests](https://github.com/golang/go/blob/go1.25.0/src/os/path_test.go)

**Containment investigation.** Python-atomicwrites flushes the directory whose entries it changed. Its rollback test preserves the original failure if cleanup also fails. That implementation cleans up a private file. For a newly created directory, CPython's `Path.rmdir` removes only an empty directory. EAIEF uses it after a failed parent flush so a second put must recreate that entry. A rollback error remains chained to the original flush error. The existing publication and duplicate checks still require a durable blob directory, tenant ancestors and root. [python-atomicwrites, 1.4.1 implementation](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/atomicwrites/__init__.py) · [rollback controls](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/tests/test_atomicwrites.py) · [CPython v3.12.12 directory removal](https://github.com/python/cpython/blob/v3.12.12/Lib/pathlib.py) · [path tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/test_pathlib.py)

| Control | Raw observation | Delivered result |
|---|---|---|
| Existing root, second put after chmod | On non-root Linux, listing the parent raised errno 13 on both revisions. The baseline opened the parent during put and raised `PermissionError(13)`. The repair never opened it. Teardown restored the original mode. | The baseline served the first blob but refused the second write. The repair returned both addresses and delivered both original byte strings. |
| Fresh nested root, then an identical put | The first candidate put flushed the parent of each of the two created directories. The second opened neither parent above the root. The injected root-creation flush failure still withheld publication on two successive puts. | The fresh and duplicate puts returned the same address. With the flush fault active the caller received `storage-error`. Removing it allowed an intact put and get. |

The real-permissions case skips only on Windows and for effective UID zero. The directory observation and the R4 controls also exercise their native Windows behavior. [R6 and R4 tests](../../tests/integration/test_storage_blob_durability.py)

## R7. SQLite driver floor and bounded failed-open shutdown

On `d162d39`, the package advertised aiosqlite 0.20 and later. The original worker, migration and conformance files produced **4 failed, 11 passed, 7 PostgreSQL skips** on each of 0.20.0, 0.21.0 **and 0.22.0**. All four failures came from the test's assumption that `Connection.stop` existed. Separately, a worker held at its shutdown notification or thread exit kept the original native open failure from the caller until an independent three-second watchdog released it. The operator should receive a path-free storage problem with the native failure available internally and a bounded shutdown wait.

**Failure investigation.** The two oldest tags implement the worker on the connection itself. In 0.22.0 a separate thread delivers a stop future awaited by the driver. In 0.22.1 the driver queues its stop and re-raises the open error immediately. Upstream's invalid-database and cancelled-connect tests check the error or running flag. They neither park the final callback nor test for an unbounded join. The package now declares `aiosqlite>=0.22,<1`. The four R3 schedules observe the native error on the real worker and respect the floor driver's awaited notification. The adapter obtains the error and worker via the sqlite3 connection factory without reading aiosqlite's private attributes. [omnilib/aiosqlite v0.20.0](https://github.com/omnilib/aiosqlite/blob/v0.20.0/aiosqlite/core.py) · [v0.21.0](https://github.com/omnilib/aiosqlite/blob/v0.21.0/aiosqlite/core.py) · [v0.22.0](https://github.com/omnilib/aiosqlite/blob/v0.22.0/aiosqlite/core.py) · [v0.22.1](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py) · [v0.22.0 failed-open tests](https://github.com/omnilib/aiosqlite/blob/v0.22.0/aiosqlite/tests/smoke.py)

**Containment investigation.** CPython's timed join bounds the native wait. Its `asyncio.to_thread` tests cover returning values and propagating failures from the executor. AnyIO tests how a deadline and a shield interact with external cancellation. A timed join alone cannot bound the floor driver's earlier wait for its stop future, and a shield alone has no expiry. EAIEF starts one one-second deadline at the native failure, arms it on the event loop, and gives the join only the remaining time. Only the join is shielded. An error during driver cleanup or join cannot replace the original SQLite exception. A worker that remains stuck when the deadline expires cannot be forcibly terminated by Python. [CPython v3.12.12 timed join](https://github.com/python/cpython/blob/v3.12.12/Lib/threading.py) · [executor bridge](https://github.com/python/cpython/blob/v3.12.12/Lib/asyncio/threads.py) · [executor tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/test_asyncio/test_threads.py) · [AnyIO 4.9.0 cancel scopes](https://github.com/agronholm/anyio/blob/4.9.0/src/anyio/_core/_tasks.py) · [deadline and shield tests](https://github.com/agronholm/anyio/blob/4.9.0/tests/test_taskgroups.py)

| Control | Raw observation | Delivered result |
|---|---|---|
| Hold the notification or thread exit | Baseline joins had no timeout. Both needed the watchdog at 3.002 s. With the one-second production deadline, the two locked-driver calls returned at 1.001–1.002 s, and the 0.22.0 calls at 1.001–1.004 s, including scheduling overhead. The controls released and joined every held worker on its live loop. | Both candidate versions returned the redacted `storage-error` with the native `SQLITE_CANTOPEN` while the worker was still parked. The watchdog was never needed. An external cancellation requested during the join took effect immediately after the cleanup scope. |
| A missing attribute during driver shutdown or join | The baseline surfaced `AttributeError` in both schedules. The repaired driver error retained the identical original `sqlite3.OperationalError` object, code 14. | Both public problems were `storage-error`. An openable SQLite database still upgraded to `0001` and reported no pending operations. |
| Installed driver range and actual floor | The regenerated lock keeps 0.22.1. The 0.22.0 wheel ships an MIT licence. The floor run used Python 3.11, all six worker, migration, conformance and blob files, and a disposable PostgreSQL 18.6 server. | All 45 floor cases passed with zero skips. The original four R3 entry points, installed migration CLI, both store adapters and the real search-only case all ran. |

The identical 18 worker and blob-durability controls produced **7 failures, 11 passes** on the old head and **18 passes** after repair. The [historical observations and public results](#historical-raw-observations-and-delivered-outcomes) below include the unmodified baseline, repair and minimum-driver measurements. The remediation comment includes the minimum-version pytest output. Lowest-dependency hosted CI remains tracked in issue #8. [Worker controls](../../tests/integration/test_storage_worker.py) · [Issue #8](https://github.com/FBAMBOO/eaief-product/issues/8)

## R8. Provisioning the blob root before serving

On December 2, 2026 two writers attempted their first put to an absent root. Each successful put needed a durable root entry. On `2e61663` the creator paused after mkdir and before the parent flush. The second caller saw a directory and returned an address. The creator's only flush then failed with EIO. The second caller had already populated the root, so removing the empty directory could not repair the missing barrier. The independent reproduction and the decision requiring explicit provisioning are on the PR. [Review 6144883448](https://github.com/FBAMBOO/eaief-product/pull/6#pullrequestreview-6144883448) · [Decision 7335227875](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7335227875)

**Failure investigation.** A search for concurrent mkdir and fsync reused Go's recursive mkdir implementation, which handles a competing creator, and its tests for an existing directory and a blocking ordinary file. An existing directory can establish that a path is usable. It cannot prove which writer synced a new entry. The independent file-publication search also found that python-atomicwrites claims a name and syncs its containing directory. Its implementation assumes that directory already exists. Extending either mechanism with creator-only rollback would leave the same unconfirmed root. [golang/go go1.25.0 mkdir](https://github.com/golang/go/blob/go1.25.0/src/os/path.go) · [tests](https://github.com/golang/go/blob/go1.25.0/src/os/path_test.go) · [python-atomicwrites 1.4.1 publication](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/atomicwrites/__init__.py) · [tests](https://github.com/untitaker/python-atomicwrites/blob/1.4.1/tests/test_atomicwrites.py)

**Containment investigation.** A parallel search for explicit storage-directory setup and idempotent sync found PostgreSQL's initdb and its sync-only command. Its tests reject a nonexistent directory for sync-only and admit an initialized cluster. PostgreSQL walks a database tree. EAIEF provisions only the configured path, confirming parents before descending. Each POSIX provisioner finishes its own root-parent flush, including after another call created the root. A failed attempt leaves completed mkdirs available for recovery. Both data methods require an existing directory and use a path-free configuration problem. A put creates tenant directories one component at a time, which also prevents implicit recreation if the root disappears between validation and mkdir. Every successful POSIX put flushes the blob directory through the root itself. [postgres/postgres REL_18_0 initdb](https://github.com/postgres/postgres/blob/REL_18_0/src/bin/initdb/initdb.c) · [filesystem sync](https://github.com/postgres/postgres/blob/REL_18_0/src/common/file_utils.c) · [initdb tests](https://github.com/postgres/postgres/blob/REL_18_0/src/bin/initdb/t/001_initdb.pl)

| Schedule | Raw filesystem observation | Delivered result |
|---|---|---|
| Two first puts, parent flush held then failed | Baseline: 1 attempted flush, 0 successes, root existed. Candidate: 0 attempts, root absent. The must-fail baseline test reported the early address. | Baseline competitor returned `sha256:a43c3032831589c9cc14e6a4844209e65d38edc0582c09927c4b2bc0967710e7`; creator received `storage-error`. Both candidate callers received HTTP 400 `invalid-configuration` with the same path-free detail. |
| Missing root, ordinary file, removal before tenant mkdir | Both missing-root methods left the path absent. The ordinary file retained its original bytes. Removal between validation and mkdir left the root absent. | Both public methods refused an unusable root. A service account still wrote and read two blobs below an existing root with a mode-0311 parent. |
| Provision, fail and recover | A nested call flushed the parents of both created entries. A repeat flushed the root parent. With errno 5 injected at either level the corresponding directory remained. A fresh call completed the interrupted barrier. Two concurrent calls each completed the root-parent flush (2 successes). | The operator received a redacted storage problem with the original OS cause on each interruption. After successful provisioning a put returned its address and get delivered the original bytes. |

The 24 local blob tests also exercised duplicate publication, the per-writer leaf-to-root barriers, integrity refusal, process isolation and recovery. Hardware power loss was not simulated. [Provisioning schedules](../../tests/integration/test_storage_blob_provisioning.py) · [Durability controls](../../tests/integration/test_storage_blob_durability.py)

## R9. Cancelling the physical SQLite open

The six handoff schedules below require the worker to finish with a live callback loop. The Architect accepted one separately tested limit for a native-failure notification stalled beyond the caller's deadline. Physical open and cleanup use the caller's loop. The subsequent R12 investigation below examines a factory that can still produce a healthy connection after this deadline. [Ruling 7335847850](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7335847850) · [Issue #9](https://github.com/FBAMBOO/eaief-product/issues/9)

On `2e61663`, the native SQLite factory had already failed when an external cancellation reached the awaiting caller immediately before aiosqlite delivered that error. The old catch handled `Exception`. Cancellation bypassed the join, the loop closed, and the worker posted its final callback to the closed loop. The caller should receive cancellation after bounded cleanup, with no worker exception in this schedule. A caller that was never cancelled should still receive the original database error.

**Failure investigation.** A search of aiosqlite's worker, failed-open code and tests compared the supported floor and lock. In v0.22.0 the connection awaits its stop notification. In v0.22.1 it enqueues stop and rethrows. In both, cancelling the driver's own future can discard a native handle while its result is in transit. The upstream cancelled-connect test checks the running flag. It does not hold notification until a one-shot loop closes or observe the native handle. Tracking only a factory that raised also misses the healthy handoff. [omnilib/aiosqlite v0.22.0 worker](https://github.com/omnilib/aiosqlite/blob/v0.22.0/aiosqlite/core.py) · [v0.22.1 worker](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py) · [failed and cancelled connection tests](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/tests/smoke.py)

**Containment investigation.** A parallel search for resource ownership on cancelled acquisition and shielded cleanup found CPython's asyncio wait and shield tests, and AnyIO's shielded-cleanup test. Cancelling the waiter can leave its child alive to settle ownership. A shield alone supplies neither a deadline nor a decision about who closes the result. EAIEF runs the physical SQLAlchemy open in its own task, records the worker as the SQLite factory starts, and observes the native error independently of driver shutdown. All unsuccessful exits start the same cleanup. The owner closes any unclaimed healthy connection while a second task joins the worker. Both share one absolute one-second deadline. Direct task cancellation and cancellation from an outer AnyIO scope reach the caller after cleanup. The normal error path keeps the original SQLite exception. Extending the original catch alone would leave a cancelled healthy handoff unowned. [CPython v3.12.12 task primitives](https://github.com/python/cpython/blob/v3.12.12/Lib/asyncio/tasks.py) · [cancellation tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/test_asyncio/test_tasks.py) · [AnyIO 4.9.0 asyncio backend](https://github.com/agronholm/anyio/blob/4.9.0/src/anyio/_backends/_asyncio.py) · [shielded cleanup tests](https://github.com/agronholm/anyio/blob/4.9.0/tests/test_taskgroups.py)

The sleep-free native-notification regression on the old head observed `notified_after_loop_close=[true]`, `unhandled=["Event loop is closed"]`. Pytest reported both an assertion failure and a teardown error from its thread-warning gate. The caller received `CancelledError`. On the repaired head the following timings are seconds from requested cancellation to the caller's exit. For every cell the worker posted on a live loop, joined within its timeout, and finished with zero uncaught exceptions and zero orphaned handles.

| Cancellation point | 0.22.0 raw elapsed | 0.22.1 raw elapsed | Delivered result |
|---|---:|---:|---|
| before-factory | 0.003507 | 0.004051 | `CancelledError` |
| native-failure | 0.001932 | 0.002764 | `CancelledError` |
| driver-notification | 0.001320 | 0.001224 | `CancelledError` |
| join | 0.001122 | 0.001135 | `CancelledError` |
| after-worker-exit | 0.000639 | 0.000926 | `CancelledError` |
| healthy-part-way | 0.002245 | 0.002583 | `CancelledError` after closing the one native handle |

The ten existing worker controls ran alongside the six schedules on both driver versions. The four failed-open entry points delivered the stable problem and each healthy database upgraded and checked cleanly. The two deliberately stalled worker controls still returned the original SQLite failure within the configured bound, and the missing-detail controls retained the original exception object. [Cancellation schedules](../../tests/integration/test_storage_open_cancellation.py) · [Failed and healthy controls](../../tests/integration/test_storage_worker.py)

### Accepted limit when the final notification outlives the deadline

The two baseline measurements at `6a5c5b7` used the same native-failure cancellation and the production one-second bound. In the positive control the join released the parked final notification. In the second schedule the test released it only after the caller's loop closed. Both delivered cancellation within the deadline plus scheduling tolerance. The original assertion required zero worker errors in both schedules. [Executable schedules](../../tests/integration/test_storage_open_cancellation.py)

| Driver | Schedule | Timed join budget (s) | Time to caller (s) | Raw final notification | Delivered to caller |
|---|---|---:|---:|---|---|
| 0.22.0 | native-failure | 0.997556 | 0.003354 | Live loop, 0 uncaught errors | `CancelledError` |
| 0.22.0 | native-failure-at-deadline | 0.999058 | 1.001098 | Closed loop, 1 uncaught `RuntimeError: Event loop is closed` | `CancelledError` |
| 0.22.1 | native-failure | 0.997313 | 0.003527 | Live loop, 0 uncaught errors | `CancelledError` |
| 0.22.1 | native-failure-at-deadline | 0.998967 | 1.000897 | Closed loop, 1 uncaught `RuntimeError: Event loop is closed` | `CancelledError` |

Before the ruling, each two-case run reported `1 failed, 1 passed, 1 error`. The final error is the genuine teardown warning promoted by pytest. No watchdog released the blocking event. The passing control demonstrates that performing the bounded join fixes the original missed-cleanup path. The failing control demonstrates that completing a timed wait can still leave an irrevocably targeted callback in the driver.

**Failure investigation.** In both tagged implementations the worker has already obtained the stop future's event loop before the test holds its thread. On resumption its result dispatch raises on the closed loop. The worker's exception dispatch then targets the same closed loop and escapes. The upstream connection test checks shutdown state and does not exercise notification past a one-shot loop lifetime. [aiosqlite v0.22.0 worker](https://github.com/omnilib/aiosqlite/blob/v0.22.0/aiosqlite/core.py#L65-L74) · [v0.22.1 worker](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py#L64-L75) · [driver tests](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/tests/smoke.py)

**Containment investigation.** CPython's cross-loop future bridge checks whether a destination loop has closed before scheduling delivery. Its tests exercise cancellation of a wrapped executor future. EAIEF's shield and timed join meet the bound, but the driver's pre-existing stop future still owns the caller's loop. Wrapping the caller's result cannot retarget that future. Extending the join until release would hold the caller past its deadline. The Architect kept opening and cleanup on the caller's loop. A library-owned loop would introduce process startup, shutdown, fork and embedding obligations while depending on driver internals. A later close can also bind a future to the caller's loop. [CPython v3.12.12 future bridge](https://github.com/python/cpython/blob/v3.12.12/Lib/asyncio/futures.py) · [wrapped-future cancellation tests](https://github.com/python/cpython/blob/v3.12.12/Lib/test/test_asyncio/test_futures.py)

The amended test allows zero or one late error in this schedule. It captures only the recorded driver's exact `RuntimeError("Event loop is closed")` after the test has closed the loop and released the worker. Every other exception is forwarded to pytest's existing hook. It verifies that the caller returned while the worker was still parked, that teardown released and joined it, and that the failed open created no database file or pooled connection. The deadline applies once, with 0.5 s scheduling tolerance in the assertion. The other six schedules require zero uncaught errors. [Architect's ruling](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7335847850) · [Tracked limit](https://github.com/FBAMBOO/eaief-product/issues/9) · [pytest 8.4.2 thread hook](https://github.com/pytest-dev/pytest/blob/8.4.2/src/_pytest/threadexception.py) · [upstream warning-as-error tests](https://github.com/pytest-dev/pytest/blob/8.4.2/testing/test_threadexception.py)

With the amended assertion all 17 worker and cancellation controls passed independently on each driver. In the accepted schedule, 0.22.0 returned cancellation in 1.001319 s and 0.22.1 returned cancellation in 1.001112 s. Each driver produced one captured closed-loop error. Zero connections reached the pool, no database file appeared and both workers exited after release. All six other handoffs completed with a live loop and zero uncaught errors.

Four scratch controls exercised the scope of the exception hook. A worker that returned quietly after late delivery passed (1 pass). Substituting a `ValueError` with the same text failed (1 failure), changing the `RuntimeError` text failed (1 failure and 1 teardown error), and raising the exact exception on an unrelated thread failed (1 failure). Pytest's thread-warning gate fired in all three negative controls.

## R10. PostgreSQL evidence for individual cases

A JUnit copy retained the `eaief_bind_tenant(text)` grant case and omitted only `test_tenant_function_requires_its_grant[asyncio-eaief_current_tenant()]`. The baseline checker accepted 47 PostgreSQL cases with exit 0. The new checker pins all 19 required pytest case names including their parameter IDs. The same 47-case input exited 1 with `Missing PostgreSQL cases ['test_tenant_function_requires_its_grant[asyncio-eaief_current_tenant()]'], unsuccessful cases []`. The complete 48-case PostgreSQL run exited 0 with `48 PostgreSQL tests executed successfully; 0 skipped.` [Gate](../../tools/check_postgres_run.py) · [Missing-parameter and skipped-case controls](../../tests/contract/test_postgres_evidence.py)

## R12. Native SQLite handle produced after the caller returns

On December 2, 2026 the Reviewer held a native factory through cancellation and the one-second cleanup deadline. The caller closed its event loop before releasing the factory to open a healthy SQLite file. The expected result was one explicit close for the resulting native handle, zero pending adapter tasks, and cancellation delivered on time. At `19a0142` the caller received `CancelledError`, but `greenlet_spawn` and `close_unclaimed` were still pending. On a live loop the Architect observed one created handle and one late close. Closing the loop first produced one created handle, zero explicit closes, an unclosed-database resource warning on CPython 3.15, and a worker error on the closed loop. Neither case admitted a connection to the pool. [Review 6145812400](https://github.com/FBAMBOO/eaief-product/pull/6#pullrequestreview-6145812400) · [Decision 7337180093](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7337180093)

**Point of failure.** The first GitHub search followed cancelled SQLite opens from the native factory to the driver's result callback. The worker in omnilib/aiosqlite v0.22.0 and v0.22.1 runs the factory and then posts its result to the caller's loop. If posting to a closed loop raises, the worker attempts to post the exception to the same loop. In v0.22.0 a cancelled open enqueues a stop and awaits its acknowledgement. In v0.22.1 it enqueues the stop and rethrows. The upstream `test_connect_base_exception` exercises a factory that raises. The v0.22.1 finalizer test exercises a dropped driver connection. Neither holds a successful native result past the caller's lifetime. Issue 259 describes a cancelled connection and a surviving worker on an earlier driver. CPython v3.13.7's SQLite finalizer and its resource-warning test explain the separate warning when the interpreter has to reclaim a live database handle. [Driver v0.22.0](https://github.com/omnilib/aiosqlite/blob/v0.22.0/aiosqlite/core.py) · [Driver v0.22.1](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py) · [Upstream tests](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/tests/smoke.py) · [Issue 259](https://github.com/omnilib/aiosqlite/issues/259) · [CPython connection finalizer](https://github.com/python/cpython/blob/v3.13.7/Modules/_sqlite/connection.c) · [CPython SQLite tests](https://github.com/python/cpython/blob/v3.13.7/Lib/test/test_sqlite3/test_dbapi.py)

**Point of containment.** The parallel search examined ownership of a resource when a waiting caller cancels. CPython v3.13.7 serializes `Future.cancel` and `set_running_or_notify_cancel` under the same condition. Its future tests check cancellation in different states. This supplies a way to make one decision across threads, but cancelling a future cannot dispose of the result of an already-running native call. FaultMaven issue 2250 examines the SQLAlchemy connect listener and a cancellation test at `0f6a81b99`. Closing a connection from the listener can help once the driver has delivered it. A late SQLite handle can remain entirely in the factory or the driver's callback queue, before that listener sees it. [CPython future implementation](https://github.com/python/cpython/blob/v3.13.7/Lib/concurrent/futures/_base.py) · [Future cancellation tests](https://github.com/python/cpython/blob/v3.13.7/Lib/test/test_concurrent_futures/test_future.py) · [FaultMaven issue 2250](https://github.com/FaultMaven/faultmaven/issues/2250) · [Listener at 0f6a81b99](https://github.com/FaultMaven/faultmaven/blob/0f6a81b99/faultmaven/infrastructure/persistence/database.py) · [Cancelled preparation test](https://github.com/FaultMaven/faultmaven/blob/0f6a81b99/tests/unit/modules/agent/test_one_commit_per_turn_1882.py)

At `89db671` the native factory and the bounded cleanup use one lock to decide who owns the handle. On expiry cleanup marks the caller released. A later factory result is explicitly closed on its creating thread, followed by a path-free driver error. If the factory already handed off a healthy handle, the owner on the live loop finishes its close. Otherwise cleanup cancels the owner and lets cancellation of the physical open finish on the caller's loop. On v0.22.0 cleanup also releases the driver's await of the queued stop acknowledgement. Waiting only for the loop owner lost the late handle at baseline. Unconditionally cancelling that owner lost a handle already in transit in the mutation below. Extending the deadline would still leave an arbitrarily late factory without an owner. [SQLite adapter](../../src/eaief/adapters/storage/sqlite/__init__.py) · [Barrier and watchdog tests](../../tests/integration/test_storage_open_cancellation.py)

**Raw observations.** The new schedules held the native factory until after caller return. In the closed-loop case the harness shut down and closed the loop before releasing the factory. The in-transit control held the driver's successful notification after the factory had returned. Each run counted explicit closes by native handle and worker-thread identity, observed pool admission, joined the released worker and collected resource warnings. The table shows Linux, CPython 3.15.2 and locked aiosqlite 0.22.1. Each row has zero pool admissions.

| Revision and schedule | Adapter tasks pending at caller return | Handles created / explicitly closed on the worker | Resource warnings | Uncaught worker errors |
|---|---|---:|---|---|
| `19a0142`, late, live loop | `close_unclaimed`, `greenlet_spawn` | 1 / 1 | 0 | 0 |
| `19a0142`, late, closed loop | `close_unclaimed`, `greenlet_spawn` | 1 / 0 | 1, `unclosed database` | 1, `RuntimeError: Event loop is closed` |
| `89db671`, late, live loop | None | 1 / 1 | 0 | 0 |
| `89db671`, late, closed loop | None | 1 / 1 | 0 | 1, `RuntimeError: Event loop is closed` |
| `89db671`, in transit, live loop | `close_unclaimed`, `greenlet_spawn` until delivery | 1 / 1 | 0 | 0 |

On CPython 3.11.18 and minimum aiosqlite 0.22.0 the before/after counts of handles, closes, tasks and worker errors matched. Python 3.11 emitted no SQLite resource warning on the baseline. Neither driver needed the watchdog. A separate observer at the adapter's exception exit recorded zero pending adapter tasks in all 18 failed or cancelled cases per driver outside the in-transit control. These include ordinary native failure, stalled driver notification and stalled worker exit.

**Delivered results and positive controls.** The late-live and late-closed callers each received `CancelledError`. On the lock, cancellation took 1.0012 / 1.0010 seconds before the repair and 1.0015 / 1.0015 seconds after it. On the floor it took 1.0013 / 1.0011 seconds before and 1.0015 / 1.0013 seconds after. The limit was one second plus 0.5 seconds of scheduling tolerance. The ordinary-open control delivered `SELECT 1` twice with one pooled connection. The original `healthy-part-way` and `native-failure-at-deadline` controls passed independently. The six-case selection on each driver changed from **2 failed, 4 passed, 5 deselected** to **6 passed, 5 deselected**. The complete cancellation and worker files gave **21 passed** per driver. Removing the worker close in a scratch copy gave **2 failed, 2 passed, 7 deselected**. Cancelling the owner of an in-transit handle gave **1 failed, 3 passed, 7 deselected**.

At R12 the driver could print a final closed-loop notification after a worker close. A healthy handle already in transit was left to the interpreter if the caller closed the loop before processing its notification. R13 adds an explicit worker close for that case. [Operator guide](../user/persistence.md) · [Decision 7337180093](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7337180093) · [Issue #9](https://github.com/FBAMBOO/eaief-product/issues/9)

## R13. A SQLite physical open can wait indefinitely

Foundation run 139, attempt 1, ended a Linux CPython 3.11.18 worker after 300 seconds while `independent_ledgers(world, 51)` was entering the 51-connection fixture. All opens should return a driver or an error. One entrant remained in the adapter’s first `asyncio.wait` with a pending physical-task waiter. The loop showed zero ready callbacks and zero timers. The native dump showed 51 idle aiosqlite workers. The reservation barrier and writer race had yet to run. The hosted log cannot identify which worker owned the pending future. [Hosted job](https://github.com/FBAMBOO/eaief-product/actions/runs/48764026479/job/149911020194) · [Original wait](https://github.com/FBAMBOO/eaief-product/blob/1870d074bb5bcece3142ba4b8785abedcad294d2/src/eaief/adapters/storage/sqlite/__init__.py#L63-L81) · [Fixture](https://github.com/FBAMBOO/eaief-product/blob/1870d074bb5bcece3142ba4b8785abedcad294d2/tests/resilience/test_budget_concurrency.py#L47-L74)

The unforced Linux trials used the hosted Python and dependency versions at `1870d07`. Each reduced trial opened 51 independent engines against one fresh WAL database. The caller received 51 distinct drivers in every batch. [Investigation and evidence archive](https://github.com/FBAMBOO/eaief-product/issues/70#issuecomment-7618652445)

| Arrangement | Trials | Stalls |
|---|---:|---:|
| Exact pytest item, one process | 5 | 0 |
| Exact item, two xdist workers both running it on one CPU | 8 | 0 |
| Exact item, covered work-stealing pair with one active worker | 2 | 0 |
| Exact item, covered work-stealing pair with a concurrent SQLite race | 2 | 0 |
| Reduced 51-open batch, one process | 60 | 0 |
| Reduced batches, two processes on one CPU | 80 | 0 |
| Reduced with callback identity tracing, one process | 8 | 0 |
| Reduced with tracing, two processes on one CPU | 16 | 0 |

In 24 traced healthy batches all 1,224 factory results reached the very future the physical task awaited. A separate fixture census identified 52 live threads, one for the world store and 51 for the ledger pools. Two imposed schedules left the same adapter wait pending with an empty loop. With a successful notification withheld, the factory had returned and all 52 threads were idle. With a stop consumed before connect, the target factory never ran, its worker had exited, and its connect future remained queued. Its stop acknowledgement belonged to another future. The other 51 workers were idle. The original reporter printed 51 opened proxies in both schedules because it excluded unassigned connections. The second schedule matches both hosted counts. The initiating event remains unknown. The earlier ruling-130 local timeout occurred in a different assessment test. [Original reporter](https://github.com/FBAMBOO/eaief-product/blob/1870d074bb5bcece3142ba4b8785abedcad294d2/tests/stall_diagnostics.py#L59-L86) · [Ruling 147](https://github.com/FBAMBOO/eaief-product/issues/70#issuecomment-7618716553)

**Point of failure.** The GitHub search for `repo:omnilib/aiosqlite _connection_worker_thread call_soon_threadsafe` followed the queue item through thread start, connector submission, result and stop. In aiosqlite 0.22.1 the worker posts the result or exception on the submitted future’s loop. A stop has its own queue item. On connect failure the locked driver enqueues stop and re-raises. Version 0.22.0 awaits that separate stop future. The upstream controls cover concurrent valid connections, an invalid file and a cancelled connector. They establish the normal path and explain the imposed schedules. They cannot supply the hosted callback history. [Connect and start](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L162-L178) · [Worker and sentinel](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L59-L75) · [Stop](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L116-L132) · [Floor driver](https://github.com/omnilib/aiosqlite/blob/a869d73678adbc14472e4ac2c31f4e706efe8ef3/aiosqlite/core.py#L135-L151) · [Concurrent success](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/tests/smoke.py#L68-L86) · [Failures](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/tests/smoke.py#L384-L408)

The related search for `repo:python/cpython _initializer_failed BrokenThreadPool filename:thread.py` found a direct refusal technique in CPython 3.11.18. The executor fails queued futures when its initializer fails and rejects later submissions. Its test checks an exceptional result or refused submission, then another refusal. Applying that technique here would require a known worker failure. A lost result on a live worker also leaves the open pending. [Fail queued requests](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/thread.py#L203-L214) · [Reject later requests](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/thread.py#L161-L175) · [Control](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/test/test_concurrent_futures/test_init.py#L69-L87)

**Point of containment.** The GitHub search for `repo:psycopg/psycopg WaitingClient PoolTimeout filename:pool_async.py` found a waiter that records expiry under the same condition used to accept a connection. The pool takes responsibility for rejected offers. Its test restores service and makes a successful query after a timeout. This covers the transfer decision. SQLite additionally requires execution of the unclaimed handle’s close on its creating thread. The follow-up search for `async_creator_fn aiosqlite filename:aiosqlite.py` in SQLAlchemy found where its SQLite DB-API adapter creates a proxy and awaits it. EAIEF uses that adapter and wraps the lifetime of the driver’s own thread before it starts. Its exit closes a still-unclaimed handle even after a lost callback or loop shutdown. [Wait and offer](https://github.com/psycopg/psycopg/blob/a10a0e7887722f0e84e2d272c483cd109cb71605/psycopg_pool/psycopg_pool/pool_async.py#L897-L930) · [Pool ownership](https://github.com/psycopg/psycopg/blob/a10a0e7887722f0e84e2d272c483cd109cb71605/psycopg_pool/psycopg_pool/pool_async.py#L774-L798) · [Recovery test](https://github.com/psycopg/psycopg/blob/a10a0e7887722f0e84e2d272c483cd109cb71605/tests/pool/test_pool_async.py#L824-L843) · [SQLAlchemy 2.1.9 connector](https://github.com/sqlalchemy/sqlalchemy/blob/41415001f434337e669e71944a15b3505c187c1e/lib/sqlalchemy/dialects/sqlite/aiosqlite.py#L286-L301) · [Driver thread construction](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L78-L90)

**Adopted bound and delivered result.** The initial deadline uses the engine’s configured `timeout_ms` (5,000 ms by default). One existing `FAILED_OPEN_WAIT_SECONDS` window covers delivery of a handle already in transit or cleanup on expiry. A late native success closes exactly once on its worker. A native call that never returns cannot be interrupted. While the event loop can run, the adapter releases a caller still waiting for handoff and keeps that connection out of the pool. Raw expiry raises the built-in `TimeoutError` without a path. The storage port returns the existing `StorageError` and keeps the raw exception as its cause. External cancellation retains precedence. Ruling 147 adopted this bound because both demonstrated waits need containment, the store already has a configured wait, and closing a native handle solely through the original notification cannot recover a withheld result. [Decision and acceptance cases](https://github.com/FBAMBOO/eaief-product/issues/70#issuecomment-7618716553)

### R13 handoff after the worker exits

The Reviewer held a real native success notification, queued a stop after the factory returned, waited for the worker to exit, then delivered the retained result. At `f80fff2`, the worker closed the handle but the adapter still handed the proxy to SQLAlchemy. Post-connect setup queued work on a dead worker. The expected outcome was a bounded refusal. In our replay both public callers needed the 1.8 s rescue watchdog. Each had one creator-thread close, zero admissions and a pending `_terminate_graceful_close` task. The healthy control delivered a query and reused the normal pool lifecycle. This is an imposed schedule. The initiating event in hosted run 139 remains unknown. [Reviewed code](https://github.com/FBAMBOO/eaief-product/blob/f80fff2422ae4d63e4dd9a8fcdc96b651e3a05b6/src/eaief/adapters/storage/sqlite/__init__.py#L63-L76) · [Former handoff](https://github.com/FBAMBOO/eaief-product/blob/f80fff2422ae4d63e4dd9a8fcdc96b651e3a05b6/src/eaief/adapters/storage/sqlite/__init__.py#L146-L154) · [Independent review](https://github.com/FBAMBOO/eaief-product/pull/72#pullrequestreview-6300216274)

These Linux CPython 3.15.2 trials used one raw engine call and one storage-port call per schedule or layout. The default driver was aiosqlite 0.22.1. The clock tests used a 150 ms engine timeout and a 250 ms final window.

| Schedule | Trials per revision | At `f80fff2` | After remediation |
|---|---:|---|---|
| Worker exits after factory return, then native result delivered | 2 | 2 watchdogs, 2 pending graceful-close tasks | Raw `TimeoutError`, public `StorageError`, zero pending tasks |
| Notification queued in the final window, loop resumes past the hard stop | 2 | Both entries refused the late physical result | Both refuse it, with one creator-thread close and zero admissions per entry |
| Healthy result delivered in the final window | 2 | Both queried successfully | Both returned 1, one admission and one creator-thread close per entry |
| Missing thread, read-only run method, missing or asynchronous stop, read-only native slot | 10 | All 10 missed the typed refusal | 10 path-free `ConfigurationError` results before any proxy await or file open |
| Cancellation with a withheld stop acknowledgement on the 0.22.0 floor | 2 | Both native handles closed, both proxies still marked open | Both callers cancelled, both proxies detached, both handles closed once |

**Ownership boundary.** The adapter and the worker take the same offered native handle under one lock. Worker exit takes it for close. If exit wins, a later successful physical result has nothing to hand over and fails with the existing timeout. If handoff wins, the pool owns the connection. Worker exit after handoff is outside issue #70. The adapter’s configured deadline covers physical handoff and its bounded cleanup while the event loop can run. SQLAlchemy starts pool connect events after its creator returns. [Pool order](https://github.com/sqlalchemy/sqlalchemy/blob/41415001f434337e669e71944a15b3505c187c1e/lib/sqlalchemy/pool/base.py#L937-L965)

There are two product paths to a pre-handoff stop. First, the driver’s `_connect` stops on an exception, including cancellation of the physical task, and re-raises. Second, once cancellation or expiry has won, the adapter detaches a completed but unclaimed proxy and queues stop if the worker still owns the handle. Neither path can return a successful handoff. Ordinary driver close and SQLAlchemy termination apply to connections already handed to the pool. The live connect coroutine, then the physical result, retain the private proxy through handoff or discard. The driver finalizer checks the native slot, which discard clears. We found no product caller that can queue a pre-handoff stop and still admit that connection. [Driver connect](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L162-L178) · [Floor connect](https://github.com/omnilib/aiosqlite/blob/a869d73678adbc14472e4ac2c31f4e706efe8ef3/aiosqlite/core.py#L135-L151) · [SQLAlchemy driver handoff](https://github.com/sqlalchemy/sqlalchemy/blob/41415001f434337e669e71944a15b3505c187c1e/lib/sqlalchemy/dialects/sqlite/aiosqlite.py#L286-L301) · [SQLAlchemy close and terminate](https://github.com/sqlalchemy/sqlalchemy/blob/41415001f434337e669e71944a15b3505c187c1e/lib/sqlalchemy/dialects/sqlite/aiosqlite.py#L239-L255)

**Failure search.** The Reviewer’s search for `site:github.com/omnilib/aiosqlite worker exit result future stop connection race` found no implementation. We searched GitHub for `repo:omnilib/aiosqlite _STOP_RUNNING_SENTINEL self._connector filename:core.py`. On 0.22.1 the worker posts each result and exits on a separate stop item. The loop assigns the native slot when it receives the connect result. The upstream tests stop an already-open connection and exercise stop after loop closure. Those cases cover shutdown but supply no arbitration for a retained success reaching a finished worker. [Worker](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L59-L75) · [Stop and close](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L116-L132) · [Result assignment](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py#L162-L174) · [Stop tests](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/tests/smoke.py#L522-L537)

**Containment search.** The Reviewer’s `site:github.com/sqlalchemy/sqlalchemy aiosqlite dead worker isolation_level connect queue` found SQLAlchemy #13039 on closing and termination. We searched `repo:python/cpython _shutdown_lock is_alive BrokenProcessPool filename:process.py`. CPython 3.11.18 fails outstanding work after a process dies and checks the broken state on submission. Its crash test expects an exceptional result. That design cannot dispose of a SQLite handle already in transit. The additional search `repo:python/cpython set_running_or_notify_cancel self._condition filename:_base.py` found cancellation and dispatch claiming the same future state under one condition. We reused the mutually exclusive claim and kept native close on the creating worker. [SQLAlchemy #13039](https://github.com/sqlalchemy/sqlalchemy/issues/13039) · [Broken pool](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/process.py#L474-L502) · [Submission](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/process.py#L788-L795) · [Crash test](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/test/test_concurrent_futures/test_deadlock.py#L154-L160) · [Cancellation](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/_base.py#L364-L382) · [Dispatch](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/concurrent/futures/_base.py#L519-L530) · [Cancellation controls](https://github.com/python/cpython/blob/26badd80b6dc7786cd8fb63c3608a31f04754219/Lib/test/test_concurrent_futures/test_future.py#L137-L161)

**Minimum driver.** On 0.22.0, normal driver close clears the native slot after awaiting stop. A withheld stop acknowledgement left a closed native handle in the slot when the bounded cleanup task was cancelled. The finalizer tried to stop the worker on an event loop that no longer existed. Discard now clears the slot before requesting stop and leaves the worker responsible for its single native close. Both cancellation cases inspect the proxy at caller return, before test teardown. [Floor close](https://github.com/omnilib/aiosqlite/blob/a869d73678adbc14472e4ac2c31f4e706efe8ef3/aiosqlite/core.py#L172-L185) · [Floor stop](https://github.com/omnilib/aiosqlite/blob/a869d73678adbc14472e4ac2c31f4e706efe8ef3/aiosqlite/core.py#L97-L105) · [Floor finalizer](https://github.com/omnilib/aiosqlite/blob/a869d73678adbc14472e4ac2c31f4e706efe8ef3/aiosqlite/core.py#L413-L429)

### R13 schedule observation on Linux

Run 143 failed while building the observation for the raw 150 ms stop-after-factory case. The test expected the delayed result to reach a stopped worker’s proxy. It indexed a timestamp that the stop callback had never set. The hosted caller result is unknown. At `33b47c4`, delaying entry to the real aiosqlite worker by 600 ms reproduced that lookup failure on both supported driver pins. On 0.22.1 the caller returned in 0.4034 s and on 0.22.0 in 0.4030 s. Both raised `TimeoutError("The SQLite connection open timed out.")`, admitted zero connections, left zero pending tasks at return, and subsequently closed their one native handle on its creating thread. These observations establish Outcome A in the reproduction. [Issue #75 and hosted record](https://github.com/FBAMBOO/eaief-product/issues/75)

Under CPU load the original factory-during-cleanup case also once admitted a handle. Its record did not include the physical deadline, so its cause remains uncertain. In a separate replay, holding the caller thread for 450 ms immediately before the physical open made the original factory finish 148 ms **before** the actual configured deadline. The adapter correctly admitted it. The original test had scheduled release relative to the earlier caller entry. Under the same hold, the corrected test released the factory 125 ms **after** the physical deadline and observed the expected refusal. [Adapter deadline and native ownership](https://github.com/FBAMBOO/eaief-product/blob/33b47c4ac1f3fb795d7aedf98b0b31b7b26024cf/src/eaief/adapters/storage/sqlite/__init__.py#L162-L192)

**Point of failure.** The searches for `CPython asyncio TestLoop advance_time` and `CPython threading Event thread synchronization tests` led to CPython v3.13.0. Its test loop owns its clock and advances it after handling ready callbacks. Its task tests check registered timer deadlines and drive cancellation and resumption. A separate thread-identity test waits for an event set by the real thread before checking the identity. EAIEF needs the operating system selector, a real SQLite connection and a real stop future. Here the worker signals the test loop at the required points. Its clock runs at monotonic wall speed up to each scripted boundary. In the late-ready case the callback queues delivery and advances the clock past the hard stop before yielding. The adapter continues to own the deadline timers, native handle and handoff decision. [Loop clock](https://github.com/python/cpython/blob/v3.13.0/Lib/test/test_asyncio/utils.py#L348-L397) · [Timer and task test](https://github.com/python/cpython/blob/v3.13.0/Lib/test/test_asyncio/test_tasks.py#L1090-L1121) · [Real thread handshake](https://github.com/python/cpython/blob/v3.13.0/Lib/test/test_threading.py#L232-L243)

**Point of containment.** The search for `CPython threading_helper wait_threads_exit join_thread failure timeout` found the v3.13.0 threading helpers. They inspect the actual end state and fail with the elapsed time and surviving thread count, or name the failed join. The threading tests use the helper around work on a real thread. A thread count cannot identify which SQLite result was withheld. The test therefore snapshots the points actually reached at caller return, emits its clock and wall observations, and checks each required point by name. An independent wall watchdog can rescue a stalled setup while the loop clock is paused. A late teardown callback cannot satisfy an at-return requirement. [Failure diagnostics](https://github.com/python/cpython/blob/v3.13.0/Lib/test/support/threading_helper.py#L73-L117) · [Thread completion control](https://github.com/python/cpython/blob/v3.13.0/Lib/test/test_threading.py#L288-L304)

**Verification.** Each 600 ms and 1,500 ms worker-entry, native-result-post and stop-acknowledgement delay passed the whole 31-item module on each driver (372 cases). Both healthy entry points returned 1. Suppressing the after-exit callback produced a named missing stop acknowledgement and a complete observation. Unconditional handoff, removal of the late-ready guard and retaining the native slot on discard each failed both targeted entry cases on both drivers, with healthy deliveries still passing. With eight CPU burners on four CPUs, the unmodified module failed 88 of 300 runs on 0.22.1 and 103 of 300 on 0.22.0. The corrected module passed all 300 on each version. The 5 ms lower-bound allowance, 400 ms upper-bound allowance and the actual timeout and grace settings are unchanged. After native readiness, the withheld-result deadline runs at wall speed. Healthy delivery additionally bounds elapsed wall time through query and return. [Task and forecast](https://github.com/FBAMBOO/eaief-product/issues/75)

## Historical raw observations and delivered outcomes

The following are the original observations for revision integrity, R1, R2–R5 and R6–R7. Each block labels its revision and separates filesystem, database and worker observations from values delivered to callers. The original remediation comments retain the corresponding test summaries. [R1 comment 7333251181](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7333251181) · [R2–R5 comment 7334130267](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7334130267) · [R6–R7 comment 7334594434](https://github.com/FBAMBOO/eaief-product/pull/6#issuecomment-7334594434)

<details>
<summary>Canonical revision reads</summary>

**Raw wire records**

```text
intact = {"created_at":"2025-01-01T00:00:00Z","created_by":"curator","digest":"sha256:d40e31625ba94a43b39bad315982c06a3494f6f58b3ae3ba5f8c90c0ef35d165","id":"prm_00000000-0000-7000-8000-000000000001","revision":1,"tenant":"workshop","text":"Reviewed reading"}
edited = {"created_at":"2025-01-01T00:00:00Z","created_by":"curator","digest":"sha256:d40e31625ba94a43b39bad315982c06a3494f6f58b3ae3ba5f8c90c0ef35d165","id":"prm_00000000-0000-7000-8000-000000000002","revision":1,"tenant":"workshop","text":"Changed reading"}
```

**Delivered reads**

```text
intact = {"created_at":"2025-01-01T00:00:00Z","created_by":"curator","digest":"sha256:d40e31625ba94a43b39bad315982c06a3494f6f58b3ae3ba5f8c90c0ef35d165","id":"prm_00000000-0000-7000-8000-000000000001","revision":1,"tenant":"workshop","text":"Reviewed reading"}
edited = {"detail":"The stored wire record failed integrity verification.","status":500,"title":"Stored data failed verification","type":"urn:eaief:problem:storage-integrity"}
```

</details>

<details>
<summary>R1 publication</summary>

**Raw baseline 547a58b**

```text
files_in_other_namespace_after_interrupt = 0
get_other_after_interrupt_cause = {"errno":null,"type":"NoneType"}
get_other_before_put_cause = {"errno":null,"type":"NoneType"}
interrupted_put_cause = {"errno":null,"type":"NoneType"}
staged_before_claim = "An intact English observation."
state_before_interrupt = {"final_exists":false,"stage":"An intact English observation."}
winner_after_claim = "An intact English observation."
winner_before_claim = "Edited observation."
```

**Delivered baseline 547a58b**

```text
fresh_get = "An intact English observation."
fresh_put = "sha256:5f3804a6f8953cf88cf58881c9379ea9af41aac980dd53941aa92f99b98496ed"
get_after_claim = "An intact English observation."
get_other_after_interrupt = {"detail":"Blob unavailable.","status":404,"title":"Record unavailable","type":"urn:eaief:problem:record-not-found"}
get_other_before_put = {"detail":"Blob unavailable.","status":404,"title":"Record unavailable","type":"urn:eaief:problem:record-not-found"}
interrupted_put = {"detail":"Could not publish the blob.","status":500,"title":"Storage failure","type":"urn:eaief:problem:storage-error"}
put_over_competing_bytes = "sha256:5f3804a6f8953cf88cf58881c9379ea9af41aac980dd53941aa92f99b98496ed"
```

**Raw repair 2d28399**

```text
files_in_other_namespace_after_interrupt = 0
get_after_claim_cause = {"errno":null,"type":"NoneType"}
get_other_after_interrupt_cause = {"errno":2,"type":"FileNotFoundError"}
get_other_before_put_cause = {"errno":2,"type":"FileNotFoundError"}
interrupted_put_cause = {"errno":13,"type":"PermissionError"}
put_over_competing_bytes_cause = {"errno":null,"type":"NoneType"}
staged_before_claim = "An intact English observation."
state_before_interrupt = {"final_exists":false,"stage":"An intact English observation."}
winner_after_claim = "Edited observation."
winner_before_claim = "Edited observation."
```

**Delivered repair 2d28399**

```text
fresh_get = "An intact English observation."
fresh_put = "sha256:5f3804a6f8953cf88cf58881c9379ea9af41aac980dd53941aa92f99b98496ed"
get_after_claim = {"detail":"Stored bytes disagree with the blob address.","status":500,"title":"Stored data failed verification","type":"urn:eaief:problem:storage-integrity"}
get_other_after_interrupt = {"detail":"Blob unavailable.","status":404,"title":"Record unavailable","type":"urn:eaief:problem:record-not-found"}
get_other_before_put = {"detail":"Blob unavailable.","status":404,"title":"Record unavailable","type":"urn:eaief:problem:record-not-found"}
interrupted_put = {"detail":"Could not publish the blob.","status":500,"title":"Storage failure","type":"urn:eaief:problem:storage-error"}
put_over_competing_bytes = {"detail":"Existing bytes disagree with the blob address.","status":500,"title":"Stored data failed verification","type":"urn:eaief:problem:storage-integrity"}
```

</details>

<details>
<summary>R2–R5 durability, operator commands and privileges</summary>

**Raw baseline 2d28399**

```text
barriers_before_release = [{"entry":"staged-file","final_visible":false}]
bytes_after_refusal = "A durable English observation."
eaief_bind_tenant(text)_ungranted_sqlstate = "00000"
eaief_current_tenant()_ungranted_sqlstate = "00000"
function_acl = [["eaief_bind_tenant",true,false,true],["eaief_current_tenant",true,false,true]]
successful_barriers = []
```

**Delivered baseline 2d28399**

```text
eaief_bind_tenant(text)_ungranted = "call succeeded"
eaief_current_tenant()_ungranted = "call succeeded"
get_after_release = "A durable English observation."
granted_tenant = "Library"
interrupted = "sha256:057a2364924706da2923a02c8ffe39eaa3c959e239474abfd93b9f64ad5ad59c"
put_after_release = "sha256:057a2364924706da2923a02c8ffe39eaa3c959e239474abfd93b9f64ad5ad59c"
still_interrupted = "sha256:057a2364924706da2923a02c8ffe39eaa3c959e239474abfd93b9f64ad5ad59c"
```

**Raw repair d162d39**

```text
barriers_before_release = [{"entry":"preexisting-parent","final_visible":false},{"entry":".","final_visible":false},{"entry":"new","final_visible":false},{"entry":"staged-file","final_visible":false},{"entry":"new/store/4c6962726172794c6962726172794c6962726172794c6962726172794c696272/6172794c6962726172794c6962726172794c696272617279/blobs","final_visible":true},{"entry":"new","final_visible":true},{"entry":"new/store/4c6962726172794c6962726172794c6962726172794c6962726172794c696272/6172794c6962726172794c6962726172794c696272617279/blobs","final_visible":true}]
bytes_after_refusal = "A durable English observation."
eaief_bind_tenant(text)_ungranted_sqlstate = "42501"
eaief_current_tenant()_ungranted_sqlstate = "42501"
function_acl = [["eaief_bind_tenant",false,true,true],["eaief_current_tenant",false,true,true]]
interrupted_cause = ["OSError",5]
still_interrupted_cause = ["OSError",5]
successful_barriers = [{"entry":"new","final_visible":true},{"entry":"new/store/4c6962726172794c6962726172794c6962726172794c6962726172794c696272/6172794c6962726172794c6962726172794c696272617279/blobs","final_visible":true},{"entry":"new/store/4c6962726172794c6962726172794c6962726172794c6962726172794c696272/6172794c6962726172794c6962726172794c696272617279","final_visible":true},{"entry":"new/store/4c6962726172794c6962726172794c6962726172794c6962726172794c696272","final_visible":true},{"entry":"new/store","final_visible":true}]
```

**Delivered repair d162d39**

```text
eaief_bind_tenant(text)_ungranted = "permission denied"
eaief_current_tenant()_ungranted = "permission denied"
get_after_release = "A durable English observation."
granted_tenant = "Library"
interrupted = {"detail":"Could not publish the blob.","status":500,"title":"Storage failure","type":"urn:eaief:problem:storage-error"}
put_after_release = "sha256:057a2364924706da2923a02c8ffe39eaa3c959e239474abfd93b9f64ad5ad59c"
still_interrupted = {"detail":"Could not publish the blob.","status":500,"title":"Storage failure","type":"urn:eaief:problem:storage-error"}
```

**Delivered operator commands**

```text
migrate = [1,{"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}]
audit = [1,{"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}]
upgrade = [0,"0001 (head)"]
check = [0,"No new upgrade operations detected."]
```

</details>

<details>
<summary>R6–R7 permissions and worker shutdown</summary>

**Raw baseline d162d39**

```text
euid = 1001
driver = "0.22.1"
parent_mode = "0o311"
list_parent_errno = 13
second_put_cause = ["PermissionError",13]
opened_parent_on_second_put = true
parents_flushed_at_creation = ["above supplied ancestor",".","new"]
thread-exit = {"elapsed_seconds":3.0019,"watchdog_released_worker":true,"blocked_before_return":true,"alive_on_return":false,"join_timeouts":[null],"sqlite_error":"SQLITE_CANTOPEN"}
driver-notification = {"elapsed_seconds":3.0019,"watchdog_released_worker":true,"blocked_before_return":true,"alive_on_return":false,"join_timeouts":[null],"sqlite_error":"SQLITE_CANTOPEN"}
missing_driver_detail = {"native_code":"SQLITE_CANTOPEN","delivered_error_class":"AttributeError","same_native_cause":false}
```

**Delivered baseline d162d39**

```text
first_put = "sha256:153030c6b1edc8ae54d525c1af3f9018d6ed44443b87fe5854818b773de63ef7"
second_put = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"Could not publish the blob."}
first_read = "First English observation."
created_put = "sha256:38c5915ebd8193e52986339fb97eeee6bb13c2b7897615ab4f7a3133abd3c87d"
thread-exit = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
driver-notification = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
missing_driver_detail = {"exception":"AttributeError"}
upgrade = "0001 (head)"
check = "No new upgrade operations detected."
```

**Raw repair 2e61663**

```text
euid = 1001
driver = "0.22.1"
parent_mode = "0o311"
list_parent_errno = 13
opened_parent_on_second_put = false
parents_flushed_at_creation = [".","new"]
thread-exit = {"elapsed_seconds":1.0014,"watchdog_released_worker":false,"blocked_before_return":true,"alive_on_return":true,"join_timeouts":[0.9985673860646784],"sqlite_error":"SQLITE_CANTOPEN"}
driver-notification = {"elapsed_seconds":1.0011,"watchdog_released_worker":false,"blocked_before_return":true,"alive_on_return":true,"join_timeouts":[0.9993086750619113],"sqlite_error":"SQLITE_CANTOPEN"}
missing_driver_detail = {"native_code":"SQLITE_CANTOPEN","delivered_error_class":"StorageError","same_native_cause":true}
```

**Delivered repair 2e61663**

```text
first_put = "sha256:153030c6b1edc8ae54d525c1af3f9018d6ed44443b87fe5854818b773de63ef7"
second_put = "sha256:e69181cbcd84f113fb1ce67fc1a4f46aeefece93035d5838ef28b7fdf171fd15"
second_read = "Second English observation."
first_read = "First English observation."
created_put = "sha256:38c5915ebd8193e52986339fb97eeee6bb13c2b7897615ab4f7a3133abd3c87d"
thread-exit = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
driver-notification = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
missing_driver_detail = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
upgrade = "0001 (head)"
check = "No new upgrade operations detected."
```

**Raw minimum driver 0.22.0**

```text
euid = 1001
driver = "0.22.0"
parent_mode = "0o311"
list_parent_errno = 13
opened_parent_on_second_put = false
parents_flushed_at_creation = [".","new"]
thread-exit = {"elapsed_seconds":1.0014,"watchdog_released_worker":false,"blocked_before_return":true,"alive_on_return":true,"join_timeouts":[0.9981475149979815],"sqlite_error":"SQLITE_CANTOPEN"}
driver-notification = {"elapsed_seconds":1.0031,"watchdog_released_worker":false,"blocked_before_return":true,"alive_on_return":true,"join_timeouts":[],"sqlite_error":"SQLITE_CANTOPEN"}
missing_driver_detail = {"native_code":"SQLITE_CANTOPEN","delivered_error_class":"StorageError","same_native_cause":true}
```

**Delivered minimum driver 0.22.0**

```text
first_put = "sha256:153030c6b1edc8ae54d525c1af3f9018d6ed44443b87fe5854818b773de63ef7"
second_put = "sha256:e69181cbcd84f113fb1ce67fc1a4f46aeefece93035d5838ef28b7fdf171fd15"
second_read = "Second English observation."
first_read = "First English observation."
created_put = "sha256:38c5915ebd8193e52986339fb97eeee6bb13c2b7897615ab4f7a3133abd3c87d"
thread-exit = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
driver-notification = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
missing_driver_detail = {"type":"urn:eaief:problem:storage-error","title":"Storage failure","status":500,"detail":"The database operation failed."}
upgrade = "0001 (head)"
check = "No new upgrade operations detected."
```

</details>
