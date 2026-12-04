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
