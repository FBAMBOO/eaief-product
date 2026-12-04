# First installation of the built-in types

With coverage enabled, the first governed installation of all 34 built-ins on a fresh SQLite database had a median operation time of 1.417 seconds serially and 1.655 seconds with two workers. The maximum reached 2.451 seconds. The acceptance limits are a median below 0.5 seconds and a maximum below one second on each store in each execution mode. Both the administrative deadline and its retry rules apply throughout. [Issue and original observations](https://github.com/FBAMBOO/eaief-product/issues/33)

## Point of failure

The original cold SQLite profile recorded 34 full schema checks, 170 model reconstructions from JSON and 476 SQL statements. Each built-in followed the registration path for a single mutable index head. The service constructed its type revision by encoding a definition and immediately decoding it. After writing three index entries it re-read the head it had just created. Each repository also verified the incoming wire envelope. The service now supplies the immutable schema directly to the typed constructor and retains the checked index entry. The packaged validation record is keyed by name and canonical schema digest. The covered SQLite serial control for those changes alone still took 1.207 to 1.444 seconds, with a median of 1.291 seconds across 20 fresh fixtures. [Stage 1 source searches and profile](https://github.com/FBAMBOO/eaief-product/issues/33#issuecomment-7400343172)

The SQL adapter reads the tenant's existing heads together. For the missing types it verifies each canonical envelope and writes four groups in the same governed transaction. These are the first type revisions, the three index aliases per type, the validations and the notices on their newly created validation streams. The primary keys enforce first revision and first stream sequence. A store with only the single-record interface uses the existing writer. The content, index values and notices come from the same constructors on both paths.

The stage 1 sources were python-jsonschema v4.23.0 for the distinction between checking a schema and using a validator, and SQLAlchemy rel_2_0_40 for parameterized multi-row inserts. Their examples supply neither the tenant lock nor the link between each type, validation and event. For the redundant reconstruction, Pydantic v2.12.5 builds a Python path which can accept an existing typed instance. Its tests check identity preservation and also show why mutable contents require care. EAIEF's schema value owns immutable canonical bytes. The storage adapter continues to decode and check the complete wire record. [Pydantic schema construction](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/_internal/_generate_schema.py) · [Instance controls](https://github.com/pydantic/pydantic/blob/v2.12.5/tests/test_main.py#L1407)

## Point of containment

A first packaged type uses the release check only after comparing the complete set of shipped names and their actual canonical digests against the recorded values. Each type must match its own verified schema bytes. The release contract separately runs the full Draft 2020-12 meta-schema check over every shipped schema. The tenant registration path performs that check on every new request, including a repeated submission of a previously accepted custom schema. The controls use a valid custom object schema and an invalid type keyword.

For digest verification, pip 25.3 hashes the supplied bytes, compares the result to the declared hashes and refuses a mismatch. Its resolver tests exercise both matching and mismatched hashes. A hash verifies correspondence to a prior value. Schema validity additionally requires the independent full check, including when content and its recorded digest change together. [pip hash implementation](https://github.com/pypa/pip/blob/25.3/src/pip/_internal/utils/hashes.py#L69) · [Matching and mismatched controls](https://github.com/pypa/pip/blob/25.3/tests/functional/test_new_resolver_hashes.py#L220)

The stage 1 transaction search found SQLAlchemy rel_2_0_40 tests that verify visibility after rollback and after commit. Here the interruption controls read actual type revisions, all three aliases, validations and notices from a new physical connection. They interrupt after the head read, after each write group and on each side of the native commit. They repeat the same request and also exercise a tenant with one existing type and a fully installed tenant. [SQLAlchemy transaction tests](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_40/test/engine/test_transaction.py)

## Reproduction

The execution report and evidence archive retain the phase readings, pytest outcomes, cold and warm profiles and failure controls separately. The timing subject is the original first call in the shipped-type addressability test. Each of the four campaigns uses 20 independent migrated fixtures. The two-worker campaigns use pytest-xdist work stealing. The observer reads the native operation accumulator and samples the host for competing test suites. The deterministic content control reads every stored type's identifier, numeric revision and canonical digest and compares every resolved semantic address and its full result digest to observations made on revision 58618a4.

| Cold SQLite operation under the same profiler | 58618a4 | Grouped installation |
|---|---:|---:|
| Operation wall time | 1.648 s | 0.241 s |
| Draft 2020-12 schema checks | 34 / 0.457 s | 0 / 0 s |
| Pydantic JSON reconstructions | 170 / 0.568 s | 102 / 0.065 s |
| Canonical JSON calls | 749 / 0.189 s | 545 / 0.150 s |
| Content digest calls | 238 / 0.067 s | 238 / 0.071 s |
| SQL statements and cursor time | 476 / 0.189 s | 5 / 0.005 s |

Cumulative profiler timings overlap. In the separately measured covered test, PostgreSQL met both limits in both modes. SQLite met both limits serially. Under two workers its median was 0.258 seconds and its maximum was **1.201560 seconds**. Sample 18 on worker 0 had no retry. All 80 calls returned normally. The host observer saw no other test suite and did not identify the cause of the longer interval. The maximum remains in the series and T1 is open.

## Ruling 62 — timing the first call on an idle host

### Point of failure

In the original 13:39–13:41 UTC SQLite run, both workers slowed together. In start order, samples 17, 7, 18, 8, 19 and 9 took 0.426–1.202 s in the operation and 0.184–0.313 s in authorization. The other fourteen operations took 0.219–0.261 s. The one-minute load average rose from 1.20 to 2.52. Those records contain wall time only. The cause of sample 18 remains unknown. The original archive is preserved byte for byte. [Ruling and original figures](https://github.com/FBAMBOO/eaief-product/issues/33#issuecomment-7413873983)

The failure-point search used `process CPU time`, `real time`, `sleep` and `benchmark` on GitHub. Google Benchmark v1.9.1 reads `CLOCK_PROCESS_CPUTIME_ID` on Linux. Its threading tests exercise real time alongside process CPU time, and its sleep test measures elapsed time across a deliberate delay. One worker's clock includes its threads but cannot account for a sibling worker or database backend. The external observer records both the worker's CPU and elapsed time on the first real call. The T1 duration still comes from the native operation phase. [Clock implementation](https://github.com/google/benchmark/blob/c58e6d0710581e3a08d65c349664128a8d9a2461/src/timers.cc#L142) · [Threading test](https://github.com/google/benchmark/blob/c58e6d0710581e3a08d65c349664128a8d9a2461/test/internal_threading_test.cc#L46) · [Sleep test](https://github.com/google/benchmark/blob/c58e6d0710581e3a08d65c349664128a8d9a2461/test/benchmark_test.cc#L195)

### Point of containment

The containment search used `proc/stat`, `iowait`, `steal`, `cgroup v2 cpu.stat`, `usage_usec` and `tests` on GitHub. Prometheus procfs v0.17.0 reads the machine-wide CPU fields in ticks and checks the conversion against a fixture. OpenContainers cgroups v0.0.5 reads cumulative `usage_usec` for a cgroup. Its v1 accounting tests check expected usage values. Those tests do not establish v2 membership for this run. A local preflight verified that a dedicated v2 group accounted for an exited child and contained the private PostgreSQL 19 postmaster and a restricted connection's backend. Neither upstream implementation defines an idle threshold. [procfs implementation](https://github.com/prometheus/procfs/blob/61fe41207276bc95c4c391762e9ef137385e8a5d/stat.go#L83) · [procfs test](https://github.com/prometheus/procfs/blob/61fe41207276bc95c4c391762e9ef137385e8a5d/stat_test.go#L18) · [cgroup v2 implementation](https://github.com/opencontainers/cgroups/blob/6a793b6ea778415b3c0f7a3d2efdb70c786fad92/fs2/cpu.go#L79) · [Accounting test](https://github.com/opencontainers/cgroups/blob/6a793b6ea778415b3c0f7a3d2efdb70c786fad92/fs/cpuacct_test.go#L26)

At each boundary the observer records host ticks for busy work (user, nice, system, IRQ and soft IRQ), idle, I/O wait and steal. It subtracts CPU used by the run's cgroup from the host's busy time. Guest ticks already contribute to user and nice. Each decision uses the signed difference and the exact elapsed nanoseconds at the fixed limit of 0.25 processor-seconds per second. Load and I/O pressure are supplementary observations. The same calculation covers the 30 seconds before launch. A single invalid sample voids the full series.

Both scratch controls used 20 fresh SQLite fixtures, one worker, coverage enabled and the original addressability test. The foreign-load process ran in a separate cgroup. For the delay control the scratch copy awaited 1.1 s once inside the operation that writes the missing types. Both start gates passed. The normal test assertions passed in all 40 runs.

| Scratch control | Start gate, foreign CPU s/s | Operation min / median / max, s | Samples within host bound | Series decision |
|---|---:|---|---:|---|
| Deliberate foreign processor load | 0.104636 | 0.211636 / 0.222568 / 0.248387 | 0/20 | Void, as required |
| 1.1 s delay inside the operation | 0.107298 | 1.310059 / 1.315796 / 1.380483 | 17/20 | Void, so the required valid T1 failure was not demonstrated |

Delay-control samples 5, 6 and 7 had foreign CPU rates of 0.816652, 1.080010 and 1.112142 s/s. Every delayed operation exceeded the one-second limit. Ruling 62 requires all 20 samples to qualify, so the 17 individually valid readings cannot establish a series result. Measurement stopped at this control. SQLite serial, SQLite two-worker, PostgreSQL 19 serial and PostgreSQL 19 two-worker each have zero candidate attempts and no first valid series. T1 remains unmet. The evidence keeps per-call counters, phase vectors and the original failure separately from pytest outcomes and series decisions. [Draft PR and execution report](https://github.com/FBAMBOO/eaief-product/pull/41)

## Ruling 63 — first valid measurements

Ruling 63 kept the accounting, idle threshold, 30-second gate, delay patch and two T1 timing limits. It applied the five-attempt rule to the delay control. The original load control remains accepted. The original delay series counts as attempt 1. That series predates the foreign-process snapshots, so the processes responsible for its three invalid calls are unknown. The original 1.2015604459447786 s observation also has no worker or foreign CPU breakdown. [Ruling 63](https://github.com/FBAMBOO/eaief-product/issues/33#issuecomment-7414919767)

The external observer now records a process inventory immediately before starting pytest and immediately after it returns. The reader runs in the measurement cgroup. Each inventory records the PID, command name, process start ticks and cumulative user and system ticks of each process outside that group. Matching PID and start ticks distinguishes reused PIDs. These inventories help explain a void series. The per-call validity decision still uses only host busy time, group usage and the elapsed time of the call. No other Developer check ran during a series.

| SQLite serial control | Attempt | Within host bound | Highest foreign CPU, s/s | Operation min / median / max, s | Decision |
|---|---:|---:|---:|---|---|
| Foreign CPU load | 1 | 0/20 | 1.371284 | 0.211636 / 0.222568 / 0.248387 | Void as required |
| 1.1 s delay | 1 | 17/20 | 1.112142 | 1.310059 / 1.315796 / 1.380483 | Void, samples 5–7 |
| 1.1 s delay | 2 | 19/20 | 0.250665 | 1.308589 / 1.315157 / 1.344176 | Void, sample 5 |
| 1.1 s delay | 3 | 19/20 | 0.385285 | 1.309017 / 1.318012 / 1.363429 | Void, sample 17 |
| 1.1 s delay | 4 | 20/20 | 0.115105 | 1.303268 / 1.307634 / 1.323953 | Valid T1 failure, control passed |

The deliberately loaded series recorded the burner as PID 1070647 in its own service. For delay attempts 2 and 3, `MainThread` (PID 354961) had the largest visible whole-series CPU increase, 9.33 and 9.57 s respectively. On attempt 2, `tailscaled` (123117) used 0.94 s, `claude` (1079458) 0.65 s and `codex` (1069018) 0.42 s. On attempt 3, those processes used 0.29, 0.40 and 0.42 s. All 31 and 34 positive process deltas, respectively, are retained. Five start-only processes on attempt 3 had exited by the second snapshot. Two endpoints cannot assign any one process to a particular invalid call or measure a process that started and exited between snapshots.

**T1 was met in all four cells on the first valid series of 20 fresh installations per cell.** The candidate was `c0e6e76edb2c77392dae3019e974286e2886cf37`, with coverage enabled on the original acceptance node. Every cell qualified on its first attempt, with no void candidate series. The process and phase observations are retained separately from pytest outcomes and series decisions.

| Candidate cell | Attempt | Within host bound | Highest foreign CPU, s/s | Operation min / median / max, s | >0.5 s | ≥1 s | Retries / errors |
|---|---:|---:|---:|---|---:|---:|---:|
| SQLite, serial | 1 | 20/20 | 0.195488 | 0.194457 / 0.202744 / 0.224731 | 0 | 0 | 0 / 0 |
| SQLite, two workers | 1 | 20/20 | 0.249047 | 0.206230 / 0.239060 / 0.422123 | 0 | 0 | 0 / 0 |
| PostgreSQL 19, serial | 1 | 20/20 | 0.227692 | 0.213455 / 0.223936 / 0.231283 | 0 | 0 | 0 / 0 |
| PostgreSQL 19, two workers | 1 | 20/20 | 0.210963 | 0.225592 / 0.239433 / 0.261883 | 0 | 0 | 0 / 0 |

A separate calculation from the raw kernel ticks and elapsed nanoseconds reproduced all 180 sample decisions, every gate, all nine series outcomes and the first valid selection in each cell. The earlier failure remains in its original archive. [PR #41 execution report](https://github.com/FBAMBOO/eaief-product/pull/41#issue-contents)
