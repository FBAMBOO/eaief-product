# Closing a SQLite connection after a cancelled statement

[Issue #23](https://github.com/FBAMBOO/eaief-product/issues/23), rulings 320 and 321. All data is synthetic.

## Record

- **Trigger:** a SQLite statement is cancelled while it runs, its connection is closed, and the event loop ends at once.
- **Expected:** the close returns, the worker thread ends, the loop ends and nothing is printed.
- **Observed at `94185ec`:** the loop never ends. 40 of 40 runs hung, with SQLAlchemy 2.1.9, aiosqlite 0.22.1 and CPython 3.15.2 (the locked environment).
- **What waits, and on what:** the main thread is in `asyncio.runners._cancel_all_tasks`, in the loop's `select`. The one task left is `AsyncAdapt_aiosqlite_connection._terminate_graceful_close`. It waits in `aiosqlite.Connection.close` (`core.py`, line 214) for the future of a stop. The worker thread is gone and one item is left in its queue.

```
worker alive: False   queued items: 1
task _terminate_graceful_close   cancelling 1
    sqlalchemy/dialects/sqlite/aiosqlite.py 241 _terminate_graceful_close
    aiosqlite/core.py 214 close
main thread: runners.py _cancel_all_tasks -> base_events.py run_until_complete -> selectors.py select
```

The earlier report had 17 of 26. Here the function in the statement holds the worker until the cancellation has reached the close, so the order is fixed and every run hangs.

**A separate defect from #9.** #9 is about an open that fails, is cancelled or arrives late, before the pool owns the connection. This one begins after the handoff, at the close.

## Point of failure

1. SQLAlchemy closes the connection of a cancelled statement in a shielded task. Cancelled again, it also calls the driver's `stop`.
2. Each call of `stop` queues one more stop. The worker leaves at the first.
3. The close then queues its own stop and waits for the answer. No thread is left to give it.
4. The end of the loop cancels that task once. If the task is still at its first wait, the cancellation is used up there and nothing ends the second wait.

Correction, in `src/eaief/adapters/storage/sqlite/__init__.py`:

| Part | Effect |
|---|---|
| A driver connection is stopped once | A repeated stop queues nothing and gets the first answer |
| `close` waits for the end of the worker, and a cancellation ends that wait | No task is left that the loop cannot end |
| The worker closes its own handle on every way out | Open work is rolled back, also when the loop is gone |
| A result for a closed loop is dropped | No `Event loop is closed` on standard error. This was the fault of the first trial |
| The worker closes its cursors before the handle | No lock is left behind (below) |

**Found on the way: a lock that outlives the close.** SQLite keeps a closed connection, with its transaction, for as long as one of its statements is open. A cancelled statement that returns rows leaves its cursor to the garbage collector. With collection off, the next writer got `database is locked` in 3 of 6 forms, on CPython 3.11 and 3.15, also with the first version of this correction. With the cursors closed it is 0 of 6. SQLAlchemy corrected the same thing in 2.1.10 ([#13831](https://github.com/sqlalchemy/sqlalchemy/issues/13831)).

## Point of containment

`dispose_engine` bounds a disposal and waits for the workers of connections that were given up. On expiry it gives up every pooled connection, installs an empty pool and raises `StorageError`. Workers are daemon threads, so the process can exit. It covers the store, `operator_store` (and with it `Engine.open` and the operator commands), the SQL source and the SQL tool. The last two built plain engines with the same driver and had the same defect.

A failed open is not waited for again. It has its own bound, and two existing tests hold that.

**The default is the writer wait plus one second** (ruling 322): 6 s with the usual wait of 5 s. A store takes its own `timeout_ms`. Without a store the engine's driver module carries the wait that `database_engine` was given. An explicit bound stands, also a shorter one.

The reason, measured before `5034fc1` with a fixed bound: 20 writers waited behind a held lock, each was cancelled 10 ms after it began and each engine was then disposed:

| Bound | Ended | Over the bound | Slowest that ended |
|---|---|---|---|
| 5 s | 11 | 9 | 4.996 s |
| 6 s | 20 | 0 | 5.006 s |

## Results

"Before" is the source of `94185ec` with the same tests or script.

| Case | Before | After |
|---|---|---|
| Cancelled statement, closed, loop ends: four orders | 40 of 40 hang | 0 of 120 hang |
| The same with aiosqlite 0.22.0 | 10 of 20 hang, 20 of 20 print an error | 0 of 60 hang, nothing printed |
| The same on CPython 3.11.18, aiosqlite 0.22.1 | 20 of 20 hang | 0 of 60 hang |
| The same on CPython 3.11.18, aiosqlite 0.22.0 | 10 of 20 hang, 20 of 20 print an error | 0 of 60 hang, nothing printed |
| PostgreSQL 14, with and without disposal | 0 of 60 hang | 0 of 60 hang |
| PostgreSQL 19, with and without disposal | 0 of 60 hang | 0 of 60 hang |

aiosqlite 0.22.0 differs. It has no public `stop`, so SQLAlchemy closes without a shield and logs an error for the cancellation. It hangs when the statement ends after the loop. The adapter now gives both versions the same stop, and the lower bound stays. These are the only two releases in the range `>=0.22,<1`.

Mutations of the change, one at a time, in a copy of the source:

| Mutation | Caught by |
|---|---|
| Every request queues a stop | `test_a_repeated_stop_gets_the_answer_of_the_first` |
| A cancelled close waits for the worker | the watchdog, in `test_storage_close.py` |
| A result for a closed loop is an error again | `test_a_cancelled_statement_never_holds_the_event_loop` |
| The worker does not close its handle | `test_a_cancelled_statement_never_holds_the_event_loop` |
| The worker does not close its cursors | `test_a_cancelled_cursor_leaves_no_lock`, both forms |
| A failed open is waited for again | `test_stalled_worker_returns_the_original_error_within_the_bound` |
| The disposal does not wait for workers | `test_disposal_waits_for_a_cancelled_statement_that_ends` and three more |
| Pooled connections stay after the expiry | `test_the_bound_gives_up_every_pooled_connection` |
| The caller's cancellation ends the wait | `test_the_bound_gives_up_every_pooled_connection` |
| No bound | the watchdog, in `test_storage_close.py` |
| The default is 6 s whatever the writer wait | `test_the_default_bound_outlasts_the_writer_wait` and `test_a_disposal_without_a_value_uses_the_wait_of_its_engine` |

## Corrections after the review (ruling 324)

"Before" is `125aff7`.

**A read of the stopping workers that fails (finding 3).** `Workers.idle` read the set with `tuple()`. For more than 20 workers that allocates a tuple after the set's iterator exists. A collection at that allocation can stop an abandoned driver, which changes the set, and the read raises `RuntimeError: Set changed size during iteration`. A smaller tuple usually comes from a free list and needs none. The read now uses `set.copy()`, which runs no other code between two elements.

| Forced reproduction, 300 reads, 25 stopped workers, a collection at each allocation in turn, each one stopping one more driver | Before | After |
|---|---|---|
| CPython 3.11.18 | 20 fail | 0 fail |
| CPython 3.15.2, which collects between instructions only | 0 fail | 0 fail |

`test_a_worker_that_settles_during_the_read_does_not_fail_the_disposal` holds this without a collection and without a sleep: its set changes itself while it is iterated.

**A late disposal that replaces a cancellation (findings 1 and 6).** The error of a disposal over its bound was raised from `finally`, over a cancellation in flight. `disposing` now raises it only if the caller is not cancelled, neither before nor during the disposal. The SQL tool and `operator_store`, and with it `Engine.open`, use it.

| Cancelled, bound passed | Before | After |
|---|---|---|
| Execution behind the SQL tool | stays `submitted` | `unknown_effect` |
| Operator store and `Engine.open`, cancelled by a scope, by the task, or during the disposal | `storage-error` in 6 of 6 cases | the cancellation in 6 of 6 |
| Control: not cancelled, bound passed | tool uncertain, store `storage-error` | the same |

**What a disposal leaves (finding 5).** The scene now asserts that no task but its own is left after a disposal of a statement that can end. The test of a waiting disposal runs in asyncio's debug mode, where a wake-up without the thread-safe call wakes nobody.

| Planted fault | Tests of `125aff7` | Tests now |
|---|---|---|
| The close leaves a task behind | not caught | caught by the scene, 2 cases |
| A waiter is woken without the thread-safe call | not caught | caught by `test_disposal_waits_for_a_cancelled_statement_that_ends` on every run, and by the scene when the loop is already asleep |

## Searches

Reused: WP-03 (worker, queue, stop and handoff of aiosqlite 0.22.0 and 0.22.1, SQLAlchemy #13039), WP-04 (a failed open), the WP-14 record of this stall, and #42. They cover the open, the handoff and the worker loop. They found no case of a second stop and no bound on a disposal.

**Failure.** Terms: "aiosqlite Connection.close hangs when stop() called during close", "_terminate_graceful_close aiosqlite", "aiosqlite close hang cancelled stop".

| Source read | Technique | Limits |
|---|---|---|
| [aiosqlite #403](https://github.com/omnilib/aiosqlite/issues/403) and [#404](https://github.com/omnilib/aiosqlite/pull/404) at `3982627`, with its tests | The same defect. `stop` queues once, and later callers get their own future | Open, in no release. It takes a lock in a method that the garbage collector can call. A statement whose loop is closed still ends the worker with a traceback |
| [aiosqlite `main`](https://github.com/omnilib/aiosqlite/blob/9b127cecc7de843bf4f343b6da63b641866533fb/aiosqlite/core.py) `9b127ce` | Same stop as 0.22.1 | No later release changes it |
| [SQLAlchemy `rel_2_1_10`](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_10/lib/sqlalchemy/dialects/sqlite/aiosqlite.py) against `rel_2_1_9` | Closes the cursor of a cancelled statement | The stop sequence is unchanged, so an upgrade does not correct this defect |
| [bambuddy](https://github.com/maziggy/bambuddy/blob/9a1cbfddc732226728182000e5e3b6ac8fb470ce/backend/app/core/database.py) `9a1cbfd`, with `test_cancelled_sqlite_close_3515.py` | Replaces `stop` on the driver class for the whole process. A repeat returns the first future | Changes every user of the driver in the process. A cancelled waiter cancels the shared future. The closed loop is not covered |

Adopted: one stop per connection. A repeated stop returns the first future, as in that project. The close does not wait on it, so a cancelled waiter of the future holds up no close. Not adopted: a lock, and a change to the driver's class for the process.

**Containment.** Terms: "AsyncEngine.dispose timeout hang cancelled connection", "wait_for(engine.dispose()".

| Source read | Technique | Limits |
|---|---|---|
| [luminary](https://github.com/nupsea/luminary/blob/483bb88e21b3b566b1a73b6c3e4f220e5f06a249/backend/app/database.py) `483bb88`, [xtm-one](https://github.com/XTM-One-Platform/xtm-one/blob/aacc9e6025d78f12e53ee4cfa2c008c830165bbe/backend/app/services/orchestration_reconciler.py) `aacc9e6` and [iot_security_sandbox](https://github.com/Hallous-Yassine/iot_security_sandbox/blob/47047f22d3c35c6d00edf3391b47b779efd0de81/backend/app/shutdown_lifecycle.py) `47047f2` | `asyncio.wait_for(engine.dispose(), …)` | The expiry is logged, not raised. It stops at the first connection and leaves the others in the pool. A worker outside the pool is not seen. Their tests were not read |
| [asyncpg pool](https://github.com/MagicStack/asyncpg/blob/v0.32.0/asyncpg/pool.py) `v0.32.0` | `close` ends in `terminate` on an error or a cancellation, and its text advises `wait_for` | The caller supplies the bound |
| [psycopg pool](https://github.com/psycopg/psycopg/blob/3.2.10/psycopg_pool/psycopg_pool/pool_async.py) `3.2.10` | `close(timeout=5.0)` waits for its workers and closes anyway | It bounds the pool's workers, not the close of each connection. No error on expiry |

Adopted: one budget, then give up what is left. Added: the error, every pooled connection, and the workers outside the pool.

## Limits

- `AsyncEngine.dispose()` called directly has no bound.
- The SQL source, and a host that calls `store.dispose()` or `dispose_engine` itself, can still receive the error of a late disposal over a cancellation.
- If a host task is cancelled by asyncio and the workers also pass `close_seconds`, their timeout replaces the cancellation before the disposal begins.
- A native call that never returns keeps its daemon thread until the process exits.
- An engine that is built without the adapter's driver module keeps the driver's own behaviour.
