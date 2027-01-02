# WP-13 investigations

## Before the design ruling, 2026-12-12

Baseline `2f8a7b6` has the workflow protocol and no local implementation.
The five cases below are design hazards. These are source readings, with no upstream test execution,
product fault trial or adoption verdict yet. No upstream code is copied. Search terms for each pair
are in order of failure and containment. Both searches started in parallel.

### Search log

1. `DBOS Transact py github record_operation_result recovery workflow outputs test` and `DBOS python github workflow recovery check_operation_execution tests`.
2. `github apache airflow scheduler job heartbeat zombie task test` and `github temporal server matching task queue RangeID lease conditional update tests`.
3. `github dbos transact py durable sleep end_time test` and `github temporal server user timer stale process user timer test`.
4. `github dbos transact py send recv notifications workflow test` and `github temporal server signal workflow request deduplication test`.
5. `github temporal sdk python activity retry heartbeat idempotency tests` and `github dbos transact py step recovery existing output external effects vs transaction test`.

Follow-up terms were `github kubernetes client-go leaderelection tryAcquireOrRenew TestTryAcquireOrRenew lease`,
`github temporal server user timer already fired duplicate test timer queue active task`,
`github dbos test_commit_hiccup lost step checkpoint dedup` and
`github dbos singleexec stale owner idempotency_key sleep timing unchanged replay tests`.
I searched the pinned checkouts for the implementation and test names below. The applicability
judgments refer only to these readings.

### Findings and planned controls

1. **Database checkpoint.** A worker dies after committing a result and before acknowledging it.
   DBOS [looks up a result before running and records afterwards](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L6778-L6813).
   Its [recovery control](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_dbos.py#L621-L657) resets status to pending and counts
   two workflow executions but only one step execution. To contain wrong replay it
   [reads status and step together and rejects a different function name](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4453-L4490).
   Name equality alone cannot distinguish changed inputs. Bind the stage, iteration and input digest,
   return only matching committed work and refuse conflicts. Test both commit boundaries and a clean run.
2. **Lost lease.** A paused holder can write after takeover. Kubernetes client-go
   [renews within a deadline and cancels on failure](https://github.com/kubernetes/client-go/blob/212e3fc11e88fa03855ef259187a7b0004c04c45/tools/leaderelection/leaderelection.go#L382-L409).
   Its [occupied and renewal cases](https://github.com/kubernetes/client-go/blob/212e3fc11e88fa03855ef259187a7b0004c04c45/tools/leaderelection/leaderelection_test.go#L228-L262) check
   [success and holder identity](https://github.com/kubernetes/client-go/blob/212e3fc11e88fa03855ef259187a7b0004c04c45/tools/leaderelection/leaderelection_test.go#L313-L337).
   It [explicitly lacks fencing](https://github.com/kubernetes/client-go/blob/212e3fc11e88fa03855ef259187a7b0004c04c45/tools/leaderelection/leaderelection.go#L17-L25). DBOS
   [checks ownership under a writer lock](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4098-L4124) and
   [refuses an outcome after owner replacement](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_singleexec.py#L985-L1027).
   Use a store-issued increasing fence as well as expiry. Race separate processes, then exercise
   the superseded and current writer against the same run.
3. **Durable timer.** Restarting a relative wait extends it. DBOS persists a
   [wake time and reuses the remaining duration](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L5261-L5311).
   [Replay retains both timestamps](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_workflow_introspection.py#L1396-L1417).
   Temporal checks [ordered active timers and whether anything fired](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/timer_queue_active_task_executor.go#L167-L202).
   Its [fire control](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/timer_queue_active_task_executor_test.go#L267-L285) removes the timer,
   and the [already fired case](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/timer_queue_active_task_executor_test.go#L335-L355) gets no new firing.
   Neither test proves our transactional effect. Test early, due while down and duplicate dispatch
   against one transition with the injected clock.
4. **Signals.** A lost reply can cause redelivery. DBOS derives a
   [destination-specific message ID and ignores insert conflicts](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4756-L4790).
   It [consumes and records on the same connection](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4925-L4971).
   Its [duplicate and distinct keys](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_dbos.py#L1171-L1208) show a changed payload is
   silently suppressed. That is insufficient here. Compare authenticated arguments as well as key,
   replay the identical result, refuse conflict, expiry and changed target, and accept a live answer.
5. **Lost call result.** A send and the [subsequent result write](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L6784-L6813)
   have a crash window. A DBOS [commit fault test](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_singleexec.py#L291-L318)
   checks the returned value only. It cannot prove one external effect. Reuse EAIEF's
   [incomplete observation and input](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/src/eaief/adapters/models/observations.py#L97-L138) and
   [terminal append with uncertainty](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/src/eaief/adapters/models/observations.py#L247-L266).
   The [call controls](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/tests/acceptance/test_context_calls.py#L402-L444) distinguish success,
   refusal and incomplete state before and after contact. For tools the broker
   [reconciles submitted work by status and observation](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/src/eaief/services/execution/broker.py#L1209-L1227).
   [Lost reply and repeat request](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/tests/integration/test_execution_recovery.py#L30-L44)
   count a single submission. Test interrupted and completed calls separately, including an allowed
   new model reservation and a refused one. Keep the simulator and raw observations separate from
   returned results. These unit boundaries still require a real engine kill test.

### Behavioural reference

The legacy [ShortWorkflow](https://github.com/FBAMBOO/eaief-product/blob/2f8a7b6d76d94df6a19e709f83e170ee844f6f6c/legacy/src/eaief/workflow/__init__.py#L14-L71) ties a checkpoint to
an authorised identity and checks replay bindings. Keep those behaviours. Replace the single marker
and PostgreSQL session/advisory lock assumptions with a per-run sequence and store port covering both
back ends. Drop trusted worker authority in favour of policy evaluated for each principal.

## Checkpoint 1 decisions and observations

The public kit drives three short synthetic stages. These are store transactions.
It supplies a clock and observes actual stage entries, independently of reading
the operation and the timer. The process controls use a callable installed by
the child. No environment setting or installation option can select a barrier.

| Trigger and expected protection | Raw observation | Delivered result and decision |
|---|---|---|
| Stop immediately before commit or immediately after it. Resume only uncommitted work. | SIGKILL before publication left zero checkpoints and task revision 1. SIGKILL after publication left one checkpoint and revision 2. | A fresh worker entered scope in the first case and assessment in the second. Keep the database cursor and a single publication transaction. |
| Competing workers and an obsolete lease. Admit at most one worker. | Two processes presented the same lease at every step. The losing worker recorded no entry. Expiry injected just before release rolled back the checkpoint. | One publication per stage. A fresh holder got a higher fence and reused the original logical request ID. Keep both expiry and exact store fencing. |
| Validation cancellation interrupted between two edges. Never publish a half transition. | The interrupted transaction left the task validating. | The successful command produced blocked and cancelled, each with the cancellation reason, in one commit. |
| Downtime straddles a due time. Do not restart a relative delay. | The early scan was empty. The restarted worker found the due run. The timer ended at revision 2. | One firing and one successor, then an empty scan on completion. Keep absolute due times. |
| Signal redelivery or changed arguments. Accept only the live target and the exact replay. | The same authenticated key and payload arrived twice. A changed payload, unknown name, late signal and closed target were also tried. | One receipt, one cancelled wake timer and no second transition. Reject conflicts instead of ignoring them. |
| Missing external result. Never infer a second send is safe. | No external call in this checkpoint. | No adoption claim yet. The model and broker controls belong to the later service integration checkpoints. |

### Start permit without a binding

A first SQLite start obtained a permit but stopped with `SnapshotConflict` before publishing
a run. The workflow action was outside the list that records the current identity binding.
The expected result was a pending operation for this unchanged principal. The writer correctly
refused to trust a permit it could not recheck. Keep the check and bind workflow decisions
in the existing policy writer. The retained control substitutes a permit ID with no binding.
It observes no run, then a pending operation for the same task and key with the valid binding.

Parallel searches covered `kubernetes/client-go RetryOnConflict latest version fetch update`
and `kubernetes/kubernetes storage preconditions UID resourceVersion Check`.
The client-go v0.33.0 [update procedure](https://github.com/kubernetes/client-go/blob/v0.33.0/util/retry/util.go#L73-L105)
fetches current state for a new attempt. Its [conflict and success controls](https://github.com/kubernetes/client-go/blob/v0.33.0/util/retry/util_test.go#L28-L60)
cover the retry contract. We reuse current-state comparison only. Repeating an
unauthorised operation could change its meaning. Kubernetes v1.33.0
[checks UID and version at the write](https://github.com/kubernetes/kubernetes/blob/v1.33.0/staging/src/k8s.io/apiserver/pkg/storage/interfaces.go#L137-L163).
Its [nil object test](https://github.com/kubernetes/kubernetes/blob/v1.33.0/staging/src/k8s.io/apiserver/pkg/storage/interfaces_test.go#L27-L41)
only establishes refusal when inspection is impossible. Neither upstream test covers EAIEF policy.

### Authority test inputs

Two parallel searches used `pydantic strict dataclass_exact_type json python tests` and
`pydantic literal_error strict validators invalid type`. In pydantic-core v2.33.2 the
[dataclass validator](https://github.com/pydantic/pydantic-core/blob/v2.33.2/src/validators/dataclass.rs#L563-L575)
distinguishes strict Python input from JSON.
[Python rejection](https://github.com/pydantic/pydantic-core/blob/v2.33.2/tests/validators/test_dataclasses.py#L217-L229)
and [JSON success](https://github.com/pydantic/pydantic-core/blob/v2.33.2/tests/validators/test_dataclasses.py#L1527-L1530)
demonstrate the distinction. The [literal lookup](https://github.com/pydantic/pydantic-core/blob/v2.33.2/src/validators/literal.rs#L281-L297)
and [string controls](https://github.com/pydantic/pydantic-core/blob/v2.33.2/tests/validators/test_literal.py#L78-L84)
show rejection of unknown values. They do not define the EAIEF policy vocabulary.

The initial fixtures supplied a decision effect (`deny`) as a rule, reconstructed strict
references from Python dictionaries and later tried dataclass replacement on a Lease value.
They failed before reaching the intended policy or tenant check. Use the declared rule
`forbid` and validate changed wire examples through the JSON reader. Production validation
stays unchanged. A disabled user and a policy change both yield a recorded denial and a
failed operation without a second stage entry. The valid principal and run resolve current
claims. A substituted principal or tenant yields no derived context.

## Workflow cancellation and Tool effects, ruling 180

At `70c7747` the kit cancels a completed workflow through the `WorkflowEngine`
returned by `Example.restart`. The expected result is rejection of that cancellation.
The separate source guard mistook the operation for a Tool effect. Its raw scan found
`resumed.cancel` on line 103 of `ports/testing/workflow.py`. It reported
`{'ports/testing/workflow.py': [103]}` and the boundary module ended with
`1 failed, 4 passed in 1.19s`. The targeted gate had omitted this module.

- **Failure.** Reused [WP-12's layer controls](wp-12-investigations.md#dispatch-port-dependency)
  and [effect mutation 31](wp-12-mutations.md). They establish the import and
  attribute checks but do not resolve same-named operations. Searching pylint-dev/pylint
  for logging receiver inference led to [Pylint 3.3.7](https://github.com/pylint-dev/pylint/blob/f798a4a3508bcbb8ad0773ae14bf32d28dcfdcbe/pylint/checkers/logging.py#L192-L218).
  It checks the imported name or the inferred method owner and its bases. Its
  [alias controls](https://github.com/pylint-dev/pylint/blob/f798a4a3508bcbb8ad0773ae14bf32d28dcfdcbe/tests/functional/l/logging/logging_not_lazy.py#L5-L26)
  distinguish two uses of the same method names. Our syntax scan has no such type
  inference. Register only this file and receiver. Leave the scanner unchanged.
- **Containment.** In parallel, searched pre-commit/pre-commit for `always_run filenames`.
  [Version 4.2.0](https://github.com/pre-commit/pre-commit/blob/aa48766b888990e7b118d12cf757109d96e65a7e/pre_commit/commands/run.py#L168-L190)
  can run a check without matching files and omit the filename arguments.
  [Always-run](https://github.com/pre-commit/pre-commit/blob/aa48766b888990e7b118d12cf757109d96e65a7e/tests/commands/run_test.py#L427-L439)
  and [stage selection](https://github.com/pre-commit/pre-commit/blob/aa48766b888990e7b118d12cf757109d96e65a7e/tests/commands/run_test.py#L826-L848)
  are independent. The hook cannot infer the requisite suite. Run the full default
  suite at the proposed head in addition to the focused gates. No hook was installed.

After correction the raw attribute is unchanged and the guard reports no line for
that pair. It reports line 1 for both `resumed.cancel` in an unlisted file and
`adapter.cancel` in the kit. The former layer check allowed a workflow adapter to
import `BoundTool` directly. The added rule rejects this import and direct Tool
bindings in the workflow modules while admitting the broker in the workflow service.
These are static checks on references and imports. They cannot infer runtime types.
The two boundary modules passed all 31 cases. The guards and both upstream examples
were read from source. Only the local tests were run.

## Synthetic retry signal in the public error inventory

The full default gate at `2f3e322` collected the workflow limits fixture with
`test_every_error_class_has_a_problem_contract`. The latter should see only the
declared product errors. Instead it saw the fixture's `TemporaryFailure` class.
The run ended with one failure, 2,792 passes and 999 skips. Running the two
SQLite retry cases with the inventory reproduced the split result. Both retries
behaved as intended and the inventory failed.

Reused the [WP-12 public problem research](wp-12-investigations.md#full-suite-contracts-for-lease-capabilities-and-public-errors-ruling-162).
Parallel searches covered the fixture-specific gap. For `type_subclasses_impl`
the GitHub search returned no match. [CPython 3.13.1](https://github.com/python/cpython/blob/067145177975eadd61a0c907d0d177f7b6a5a3de/Objects/typeobject.c#L612-L638)
enumerates surviving type references. Its [lifetime test](https://github.com/python/cpython/blob/067145177975eadd61a0c907d0d177f7b6a5a3de/Lib/test/test_descr.py#L5018-L5033)
shows how collection affects membership. A module-level fixture retains its
class throughout the suite. No garbage collection schedule can fix that.
For containment, the search `setattr instance` found [pytest 8.3.5's target-scoped override](https://github.com/pytest-dev/pytest/blob/b55ab2aabb68c0ce94c3903139b062d0c2790152/src/_pytest/monkeypatch.py#L226-L252)
and [restoration tests](https://github.com/pytest-dev/pytest/blob/b55ab2aabb68c0ce94c3903139b062d0c2790152/testing/test_monkeypatch.py#L25-L46).
The target determines the scope. Override only the injected error instance.

The sorted problem JSON with a supplied instance was byte-identical before and
after, including the original code and explicit retry flag. A fresh ordinary
error had no such flag. The combined control passed all three cases, including
completion after one retry and failure on exhaustion. The production exception
hierarchy and exhaustive inventory check are unchanged.

### Second user of the retry fixture

At `529be46` the inventory passed but both SQLite two-edge deadline cases failed at
a function-local import of the removed class. No worker ran in either case. Parallel
GitHub searches for `TemporaryFailure` and `pipeline` under `tests/` found no indexed
results. Reading the pinned [process tests](https://github.com/FBAMBOO/eaief-product/blob/70c7747683a989d1dc9e563b9e2dd917a47f3ca4/tests/integration/test_workflow_processes.py#L152-L183)
identified the stale import. The [shared stage examples](https://github.com/FBAMBOO/eaief-product/blob/70c7747683a989d1dc9e563b9e2dd917a47f3ca4/tests/workflow/examples.py#L75-L112)
already supply both modules with the same pipeline and driver. Put the helper there
and import it at module scope so a missing helper fails collection. Collection alone
cannot verify the crash boundary. Preserve both original messages and test the two
retry cases, the two deadline cases and the inventory together. All five passed.
The worker was killed on each intermediate edge, the prior revision survived, and
resumption committed both expected deadline transitions.

## Unexpected stage failure (180.5)

At `9823d8d` a programming exception ended the operation safely but gave the
operator no way to distinguish a programming error from another internal fault.
The SQLite control raised `RuntimeError("Private detail")`. There were zero
diagnostics, where the new assertion expects one. The operation returned
`internal-error` and the detail was absent. The two deadline controls passed.

* For the failure, the GitHub search for `record_exception exception.type` led to
  [OpenTelemetry Python](https://github.com/open-telemetry/opentelemetry-python/blob/1f5151c8337cc5df98cadb4fefd859bc8c07f634/opentelemetry-sdk/src/opentelemetry/sdk/trace/__init__.py#L1011-L1041)
  and [its exception test](https://github.com/open-telemetry/opentelemetry-python/blob/1f5151c8337cc5df98cadb4fefd859bc8c07f634/opentelemetry-sdk/tests/trace/test_trace.py#L1261-L1279).
  Keep the exception category. Its default message and stack capture would expose content.
* For containment, the GitHub search for `exc_info` in
  [CPython logging](https://github.com/python/cpython/blob/067145177975eadd61a0c907d0d177f7b6a5a3de/Lib/logging/__init__.py#L715-L723)
  and [the queue test](https://github.com/python/cpython/blob/067145177975eadd61a0c907d0d177f7b6a5a3de/Lib/test/test_logging.py#L4340-L4355)
  shows how even a downstream formatter can append a traceback. Pass only
  the run ID, cursor, attempt and nearest built-in exception class to the local
  workflow logger. Never pass the exception object. A custom exception is
  reported at the granularity of its built-in base.

The retained deadline and programming-error test checks the raw log record
and the operation separately. The corrected programming case logs one
`RuntimeError`, the deadlines log none, and the caller still sees only the
typed problem. A cancellation closes a run outside stage application, so it
has edges and no stage checkpoint. Drop the unused checkpoint outcome before
publication. An unassessed gate can label only a blocked edge.

## One invocation notice per admitted observation (175.9)

At `a162be8` three policy denials made no connection and produced no invocation
notice. The permitted control made one connection and delivered the expected
text, but readback found zero notices instead of one. The test failed on SQLite.

* Failure search, `transaction.atomic outbox` in
  [Django](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/django/db/transaction.py#L225-L293)
  and its [rollback test](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/tests/transactions/tests.py#L75-L86).
  Use the writer that appends the observation for the outbox append too.
  Atomicity covers storage and says nothing about transport.
* Containment search, `record_operation_result` in
  [DBOS](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_core.py#L802-L821)
  and its [database retry control](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_db_retry.py#L96-L126).
  Distinguish a logical operation from attempts. The observation's first
  incomplete revision is the unique booking here. Never retry an external
  operation just because its local acknowledgement was lost.

On SQLite and PostgreSQL 19 the corrected denial still had zero requests and
zero notices. A permitted call delivered its text with one committed notice.
A rolled-back first write left none. A first write that landed without an
acknowledgement left one, with no caller result. A retry after a 503 made a
second request only on renewed permission and did not produce a second
notice. Direct scripted streams and context-backed calls link their original
holds, including both dimensions before settlement. The ledger scopes those
references to the active call and clears them on exit. They carry no authority.

## Due model holds (174.36)

On `2b484d2` the SQLite interruption probe made one request in each of
the two send cases. Losing the terminal write delivered nothing but allowed
a competing reservation at expiry. Losing settlement after delivery left
a terminal observation with one attempt, yet expiry returned an unused
hold. These were the two failing cases. The no-send control passed.

* Failure search, `expire_pending_transfers` in
  [TigerBeetle](https://github.com/tigerbeetle/tigerbeetle/blob/700761beba6448ca0685f5ab112a6edc95696a83/src/state_machine.zig#L5273-L5360)
  and [the expiry boundary test](https://github.com/tigerbeetle/tigerbeetle/blob/700761beba6448ca0685f5ab112a6edc95696a83/src/state_machine_tests.zig#L2045-L2066).
  Decide expiry against the service clock in the same writer as counter updates.
  A pending transfer alone cannot tell us whether model transport started.
* Containment search, `processActivityTimeout` in
  [Temporal](https://github.com/temporalio/temporal/blob/a55758331857c781a15af304295fab0798b29fba/service/history/timer_queue_active_task_executor.go#L205-L265)
  and [its completed-activity control](https://github.com/temporalio/temporal/blob/a55758331857c781a15af304295fab0798b29fba/service/history/timer_queue_active_task_executor_test.go#L568-L647).
  Read the current durable state when the timer fires. A timer alone says
  nothing about usage. Do not carry over activity retry policy.

Bind a live hold to the first observation in the booking transaction. Both
ordinary admission and recovery classify the same stored evidence in the
ledger. The SQLite controls recover one actual call from a terminal record,
book both reserved units as unknown for the incomplete call, and release the
unused hold. No second notice or caller result is synthesized. If a single
hold covers multiple observations, one observation cannot justify reducing
the charge, so interrupted settlement keeps the whole bound.

## Changed intake identity under one request key

In the first intake probe two specifications with identical content but
different IDs shared a content digest. The SQLite caller received the
old binding instead of a conflict. A repeat with the original ID did work.

* Failure search, `model_dump exclude` in
  [Pydantic](https://github.com/pydantic/pydantic/blob/bd2d0dd0137dfa1a8fdff2529b9dfb1547980150/pydantic/main.py#L463-L472)
  and [its exclusion test](https://github.com/pydantic/pydantic/blob/bd2d0dd0137dfa1a8fdff2529b9dfb1547980150/tests/test_main.py#L1590-L1598).
  Excluded fields cannot affect the serialization. EAIEF deliberately
  excludes identity from a revision's content digest. Keep that convention.
* Containment search, `payload_validation` in
  [AWS Lambda Powertools](https://github.com/aws-powertools/powertools-lambda-python/blob/1f77778157047cedd6cd4f013aa95d9af5b8cc4a/aws_lambda_powertools/utilities/idempotency/persistence/base.py#L192-L203)
  and [its changed-field test](https://github.com/aws-powertools/powertools-lambda-python/blob/1f77778157047cedd6cd4f013aa95d9af5b8cc4a/tests/functional/idempotency/_boto3/test_idempotency.py#L419-L436).
  Check a second fingerprint under the request key. Only the selected
  fields are protected. Include the complete command, prompt, envelope,
  specification and pipeline. A changed specification ID now conflicts,
  while an identical repeat returns the first intake. The five SQLite
  intake cases preserve one prompt with its original spaces and line breaks.

## Checking the person before reading a review target

In the SQLite withheld-answer probe, the requester reached the raw reader
before the reviewer exclusion. The observed exception was `InvalidValue`
about disposition. The caller should receive `PolicyDenied` without a
content read. The reader did not return an answer to the caller.

* Failure search, permission checks before dispatch in
  [django-guardian](https://github.com/django-guardian/django-guardian/blob/54bdaf59b67ba547e3d2318d15dfd683123d2ce9/guardian/mixins.py#L332-L344)
  and [its list control](https://github.com/django-guardian/django-guardian/blob/54bdaf59b67ba547e3d2318d15dfd683123d2ce9/guardian/testapp/tests/test_mixins.py#L576-L589).
  Stop an ineligible actor before dispatch. A general permission alone
  does not establish independence from a task's requester.
* Containment search, object permission in
  [Django REST framework](https://github.com/encode/django-rest-framework/blob/4edaac7e2ea55bc57578a2753fc3bd401eea2777/rest_framework/generics.py#L98-L105)
  and [its read-only and write controls](https://github.com/encode/django-rest-framework/blob/4edaac7e2ea55bc57578a2753fc3bd401eea2777/tests/test_permissions.py#L383-L410).
  Resolve the exact object and check it again before returning it.
  These checks alone give no protection against a change of revision.

The kept control counts zero raw-reader calls for the requester and the
coordinator. A designated reviewer still needs the existing audited raw
read and a current decision permit. The stored gate row stays escalated
and its delivered answer stays absent. A permitted release gives the
requester the original bytes through a separate view. Withhold, adverse
material assessments, expiry and loss of raw access cannot grant release.

## Stale package in the supersession control

The first supersession fixture attempted a second model call after a
policy change. The context service correctly refused the old package
with `PolicyDenied`. No second observation reached the gate, so the
fixture could not exercise the expected conflict on a stale decision.

* Failure search, `refresh_from_db` in
  [Django 5.2](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/django/db/models/base.py#L697-L747)
  and [the refresh test](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/tests/basic/tests.py#L1009-L1028).
  Reload when the source changes. A policy-bound package is immutable,
  so an in-place refresh would be wrong here.
* Containment search, `incr_version` in
  [Django 5.2](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/django/core/cache/backends/base.py#L346-L360)
  and [its old/new key test](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/tests/cache/tests.py#L1014-L1026).
  Distinguish a current version from its predecessor even when content
  is equal. Retain the earlier revision here for audit.

Prepare both observations while the package is valid, then publish the
second only after opening the first review. The stored successor points
to the original delivery. The earlier decision now raises
`StorageConflict` and the unchanged-target release control succeeds.

## Structured intake interrupted before the specification write

At `7712e10` the raw effect scan returned `{'services/task_intake.py': [301]}`
and the two boundary modules ended with 1 failed and 34 passed. The receiver
was the requirements specification writer. Rechecked the two searches in
[the cancellation investigation](#workflow-cancellation-and-tool-effects-ruling-180)
using `safe_infer` and `always_run filenames`. The same pinned Pylint
and pre-commit controls apply. The scan cannot infer a receiver's type.
There is no new exemption for a submission, and the detection test for
an effect reference or its alias still runs.

A separate SQLite control cancelled between the admission read and
the specification write. The operation reported cancellation and no
task existed, yet a specification was stored. Expect no initial
specification if cancellation has already committed.

* Failure search, `select_for_update update_or_create` in
  [Django 5.2](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/django/db/models/query.py#L984-L996)
  and [the interrupted update test](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/tests/get_or_create/tests.py#L624-L679).
  Keep the check with the write. Database row locks are backend-specific,
  so use the existing authorized writer transaction.
* Containment search, `StaleDataError rows` in
  [SQLAlchemy 2.0.41](https://github.com/sqlalchemy/sqlalchemy/blob/152aa55fbba7c7ef11df4f009af8eddc3ed92eea/lib/sqlalchemy/orm/persistence.py#L946-L959)
  and [its concurrent update control](https://github.com/sqlalchemy/sqlalchemy/blob/152aa55fbba7c7ef11df4f009af8eddc3ed92eea/test/orm/test_versioning.py#L203-L227).
  Reject a stale writer. Affected-row counts cannot prove that an
  append belongs to a pending operation. Check the precise cursor,
  operation and deadline before the requirements service saves revision one.

With the bound write the interrupted case retains no task or specification.
A repeat returns the cancellation. An uninterrupted request stores the
original specification and returns a running operation. The six SQLite
intake cases and both boundary modules passed together (41 passed).

## Enrichment interrupted after settlement

A fresh holder retried an interrupted enrichment after the first retrieval
round had settled. The raw ledger already showed one actual unit at each
scope, the provider had received one request, and there was no terminal
run. The caller got `StorageConflict` for an unfinished invocation. It should
recover the durable results without paying for the retrieval twice.

* Failure search, `record_operation_result` in
  [DBOS](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4214-L4249).
  Group the operation result and commit before proceeding. Its
  [commit control](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_singleexec.py#L291-L318)
  checks the value visible to the caller, which alone cannot count charges.
* Containment search, `check_execution` and the
  [transactional owner check](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4126-L4154).
  The [handoff test](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_singleexec.py#L985-L1024)
  refuses a stale owner's final result. An owner token cannot establish
  whether an old retrieval still matches the present source generation.

Record the plan keys, result references and receipt references in the
same writer as settlement. Require a live lease on the task and match the
recomputed keys before using the stored results. Refuse the superseded
lease. With a new holder the SQLite control produced the oracle's
stop reason and decision. The ledger showed one charge and the provider
count stayed at one. This covers settlement through gate evaluation,
not the window before a retrieval has a settlement.

## Mixed module versions in a scratch selection

I changed the workflow port and the local adapter in a scratch tree after
the PostgreSQL 19 selection had started. Both new round cases stopped in
plugin discovery with `InvalidPlugin`. The other 34 passed. The same
selection on PostgreSQL 14 had passed 36 cases before that edit.

* Failure search, `sys.modules` in
  [CPython](https://github.com/python/cpython/blob/6cb20a219a860eaf687b2d968b41c480c7461909/Lib/importlib/_bootstrap.py#L1349-L1359)
  and [its cache test](https://github.com/python/cpython/blob/6cb20a219a860eaf687b2d968b41c480c7461909/Lib/test/test_importlib/import_/test_caching.py#L26-L33).
  A loaded module is reused even if a new file has appeared.
* Containment search, `ImportPathMismatchError` in
  [pytest](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/src/_pytest/pathlib.py#L595-L610)
  and [its renamed directory control](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/testing/test_pathlib.py#L206-L219).
  Comparing a path cannot detect replacement of content at that same path.

With the old port shape and new adapter the direct import raised
`ImportError` for `Invocation` and discovery reported the same
`InvalidPlugin`. A fresh process discovered `local`. This reproduces
a sufficient cause. The failed process did not preserve its inner
exception. A frozen source copy passed all six selected round and
clarification cases on SQLite and PostgreSQL 19. Keep gate sources fixed
for the full command. No change to plugin discovery.

## Reading a projected package in the scripted fixture

The first embedded positive control looked for the current package in
the generic revision repository. It raised `MissingRecord` before the
script received input. The prior projection was present.

* Failure search, `is_legacy_context` in
  [EAIEF storage](https://github.com/FBAMBOO/eaief-product/blob/9823d8de98406b042cba5169133580fe13ee0b40/src/eaief/adapters/storage/records.py#L157-L174)
  and the [comparison fixture](https://github.com/FBAMBOO/eaief-product/blob/9823d8de98406b042cba5169133580fe13ee0b40/tests/acceptance/test_context_comparison_access.py#L22-L35).
  A modern projection uses its own store.
* Containment search, `context_data` in
  [the storage port](https://github.com/FBAMBOO/eaief-product/blob/9823d8de98406b042cba5169133580fe13ee0b40/src/eaief/ports/context_storage.py#L36-L45)
  and the [integrity test](https://github.com/FBAMBOO/eaief-product/blob/9823d8de98406b042cba5169133580fe13ee0b40/tests/acceptance/test_context_projection.py#L318-L331).
  Read the exact addressed package in the test double. A fixture lookup
  cannot replace service authorization. The provider still redeems the input
  through the context service and charges the ledger.

The corrected SQLite controls retained the two original scripted replies,
delivered only the supported one and sent nothing on cancellation.

## Sharing S2 setup between catalogue and embedded checks

The extraction first omitted the semantic document and its source from
the fixture result. The original local-model control reached the raw
relation but stopped with `NameError` before the replacement-document
check. Four embedded callers had evidence but no test world for the
scripted adapter. Their operator records showed `AttributeError` at
cursor 8 and the operations failed without delivery. The other two
controls passed, including blocking the missing definition.

* Failure search, `UndefinedName` in
  [Pyflakes 3.4.0](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/checker.py#L1112-L1130)
  and its [name resolution tests](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/test/test_undefined_names.py#L7-L31).
  Check loads against visible bindings. This finds the missing locals
  but cannot prove which attributes a runtime object supplies.
* Containment search, `fixture_result` in
  [pytest](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/src/_pytest/fixtures.py#L921-L930)
  and the [value retrieval control](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/testing/python/fixtures.py#L839-L867).
  Explicitly pass the result of setup to the consumer. A resolved
  fixture alone cannot show that a verifier checked the captured value.

The loader now returns all the inputs to the original checks. Both
original controls and all five initial embedded controls passed on
SQLite. Neither the loader nor the scripted response uses the key for
input. The source fixture materializes a comparison from catalogue
readings with witnesses, which the verifier checks as a structured
record. The four delivered claims match the independent early and
late views, with and without the model. The missing definition has a
stored gap, no call and no delivered text. This does not test SQL
generation or independently verify the derivation of an arithmetic
claim by the engine.

## Clarification changes the current report

After the requester answered a real conditional requirement, the raw
specification advanced to revision two. The resume operation attempted
to reopen the previous assessment and raised `StorageConflict` before
any context went to the model. The revised specification must receive
its own evaluation.

* Failure search, `resume` in
  [LangGraph](https://github.com/langchain-ai/langgraph/blob/288f4046d72b2af31b1c5a9b3b8f5ce6a97ed0db/libs/langgraph/langgraph/pregel/_loop.py#L980-L1006)
  and the [interrupt loop](https://github.com/langchain-ai/langgraph/blob/288f4046d72b2af31b1c5a9b3b8f5ce6a97ed0db/libs/langgraph/tests/test_pregel.py#L5015-L5090).
  Resume from the saved question and re-enter the work that depends
  on its answer. A user-provided value cannot select an engine cursor.
* Containment search, `function_id` in
  [DBOS](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L4126-L4154)
  and the [commit interruption control](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_singleexec.py#L291-L318).
  Bind an operation result to the invocation and owner. A stage name
  alone cannot distinguish work on two specification revisions.

Only a bound clarification can return the cursor to the configured
assessment stage. The new iteration keys each service command and
checkpoint. After restart the stored RUN-05, RUN-08 and RUN-11 each
had iterations zero and one. The one scripted call and the delivered
comparison matched the earlier view. Alongside this case both the
supported and contradicted inspection cases passed on SQLite.
## Shutdown during active stage preparation

The SQLite control interrupted preparation after admission. The raw
store still considered the old fence live even though shutdown returned
and the caller saw a typed interruption. No model call occurred. The
worker should return its lease before another engine recovers the task.

* Failure search, `shield` in
  [AnyIO](https://github.com/agronholm/anyio/blob/ab0a88f80c7cb4c0e55b7c30ecb8f998b16f3f75/src/anyio/_backends/_asyncio.py#L470-L479)
  and [the pending cancellation test](https://github.com/agronholm/anyio/blob/ab0a88f80c7cb4c0e55b7c30ecb8f998b16f3f75/tests/test_taskgroups.py#L931-L947).
  A shield stops cancellation propagation across that scope. It cannot
  clear the native cancelling flag, which enforcement checks before
  authorizing a writer. A probe entered cleanup but never reached the
  scheduling update.
* Containment search, `shield` and `_run_to_completion` in
  [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy/blob/c3c8a1f40d787ae9e693de7130454f491589daf9/lib/sqlalchemy/ext/asyncio/engine.py#L981-L982)
  and [its cancellation sweep](https://github.com/sqlalchemy/sqlalchemy/blob/c3c8a1f40d787ae9e693de7130454f491589daf9/test/ext/asyncio/test_cancellation.py#L107-L120).
  Complete cleanup under a separate task. Closing a connection does not
  release a durable workflow lease or authorize a new holder.

A bounded child now obtains its own coordinator permit and releases only
the matching lease in the transaction that makes the run due again.
The stale lease failed its check after shutdown. No answer escaped and
the replacement engine advanced exactly the interrupted run.

## Duration of the embedded paths

With coverage, the case 041 positive statement and later S2 cases
crossed the 48-second diagnostic point in a local selection. The 041
diagnostic showed ordinary delivery witness validation. The expected
result is the same adjudication with room below the 60-second limit.

* Failure search, `activate` in
  [Temporal Python](https://github.com/temporalio/sdk-python/blob/4cfe7c3f7700b0b5054db69fe7cb52812a624402/temporalio/worker/_workflow_instance.py#L648-L659)
  and [the continuation control](https://github.com/temporalio/sdk-python/blob/4cfe7c3f7700b0b5054db69fe7cb52812a624402/tests/worker/test_workflow.py#L2659-L2684).
  Return the activation outcome directly. A completion signal cannot
  authorize a later request or substitute for a delivery read.
* Containment search, `faulthandler_timeout` in
  [pytest](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/src/_pytest/faulthandler.py#L76-L86)
  and [the subprocess control](https://github.com/pytest-dev/pytest/blob/8d99211f0ce3927eb7ee579f7b4f969da06dc787/testing/test_faulthandler.py#L83-L108).
  Keep the item timer and capture the active stack. A single stack
  sample does not prove deadlock or assign a cause.

The driver takes the suspension flag from the committed operation and
checks lease age before initiating renewal. Four covered controls
passed, but three still crossed the diagnostic point with another
selection running. The embedded fixture now installs the profile and
sources directly. It no longer creates an unrelated task to project a
first copy of the package. The embedded task still projects and reopens
its own package. The stored raw answer and the independent delivery
checks both remain. No deadline or coverage setting changed.

## Invalidation between projection and a booked call

A source dependency was invalidated after RUN-12 and before the model.
Initially the driver stopped with `StorageConflict` and no call.
The first change attempted a fresh projection. The service returned the
same address twice because all content determinants were identical.
The driver blocked the send, but the test incorrectly expected a new
address on every request.

* Failure search, `cache_clear` in
  [CPython](https://github.com/python/cpython/blob/6cb20a219a860eaf687b2d968b41c480c7461909/Lib/functools.py#L654-L661)
  and [the recomputation control](https://github.com/python/cpython/blob/6cb20a219a860eaf687b2d968b41c480c7461909/Lib/test/test_functools.py#L1333-L1339).
  Discard an invalid reuse decision. A durable evidence address must
  remain immutable, so clearing historical rows would be wrong.
* Containment search, `version_id_col` in
  [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy/blob/c3c8a1f40d787ae9e693de7130454f491589daf9/lib/sqlalchemy/orm/loading.py#L1468-L1476)
  and [the stale writer](https://github.com/sqlalchemy/sqlalchemy/blob/c3c8a1f40d787ae9e693de7130454f491589daf9/test/orm/test_versioning.py#L210-L229).
  Check the current version before accepting a result. A new request
  identifier alone says nothing about the validity of its package.

Have the context service reproject once and reopen the returned
address. Identical inputs must stay blocked while that address is
invalid. The positive control supplies a new destination token ceiling
and requires a distinct verified address, a single call using that
package, and delivery of the supported answer.

## Item duration under two workflow workers (rulings 183 and 184)

The covered PostgreSQL selections at `7b67faa` contained SQLite
items lasting 42.275 and 45.272 seconds. A previous concurrent
selection emitted three 48-second diagnostics. A large item can
still hit the 60-second process limit after the job is divided.
Ruling 183 set an initial target of at most 30 seconds including setup
and teardown. I kept the coverage and process limits intact.

### Raw timings

I merged `d2b2d03` in `35927b3`. With coverage and two workers,
the SQLite S2 later comparison with a semantic model took 52.284 s
in the eight-item baseline. The SQLite positive statement for case
041 took 47.226 s. All eight items passed. The baseline and complete
part selections had different neighbours and scheduling. Differences
in elapsed time alone do not establish a speedup.

The experiment removed two superseded policy installations and reused
only the immutable seed-41 SQL and key files. On the same host, the six
proposed selections ran all 128 original items once, using SQLite and
PostgreSQL 19. Each case had a separate database or schema. Twenty-one
items still exceeded 30 seconds. The positive SQLite 041 case took
49.045 s. Its first run through the readback checks alone took 37.218 s.
S2 later with a semantic model took 44.694 s. The clarification case
took 47.974 s, including the second assessment after restart.

I also divided the two positive SQLite cases into separately collected
phases in scratch. The initial probe directory shadowed the repository
`tests` package and plugin import failed before collection. I used a
distinct package name with the repository plugins, as in the earlier
module-loading investigation. The input item used the real services to
admit the task and configure budgets. The next item opened a fresh copy
of the closed database and checked that the source digest did not change.
The driver retained each case's own in-memory service configuration.
Even with a prepared input, the run and verification item took 35.578 s
for 041 and 31.806 s for S2. All four items passed.

Separating readback as a third item gave the following complete times
with adjacent phases on the same worker.

| SQLite case | Input | Run | Checks |
|---|---:|---:|---:|
| 041 positive statement | 13.052 s | 28.283 s | 8.304 s |
| S2 later with model | 18.882 s | 29.812 s | 2.876 s |

In ordinary collection order the same six items all passed, but the
S2 run had no prepared input on its worker and took 47.461 s. The
041 and S2 readback items had to reconstruct their inputs too, taking
46.643 and 46.593 s. The source digest check still passed. Needing
a particular preceding item on the same worker is not reliable under
work stealing or individual test selection.

### Delivered evidence

The positive 041 statement was released with the exact raw text and
the matching authorized final witness for the two subjects. The
unsupported statement was withheld in the complete S1 selection.
The gap abstention was released and the abstention on the supported
pair was withheld. The S2 later comparison still delivered 106, 82
and 86, change −20, contributions −17 and −3, and late correction
+4. Each split positive case checked the one original send, delivery,
ledger and chain. No result or policy decision was supplied by the
answer key. No delivery assertion was removed.

I discarded the setup and phase changes. The former left 21 items
over the limit. The latter could meet it only with favourable worker
placement in this trial. I retained the complete live calls and their
original checks. Precomputing delivery output or passing a ready answer
to a later item would weaken the end-to-end control. I requested a ruling before publication.

### Failure and containment searches

* Failure search, `fixture session immutable database setup serialized rollback`.
  [pytest-django database setup](https://github.com/pytest-dev/pytest-django/blob/ad5867df0bbb8ba4743694fbf5489a6b58c00a07/pytest_django/fixtures.py#L165-L202)
  selects databases for preparation once. Its
  [serialized rollback tests](https://github.com/pytest-dev/pytest-django/blob/ad5867df0bbb8ba4743694fbf5489a6b58c00a07/tests/test_database.py#L163-L175)
  preserve a seeded row and exclude a later insertion. I tried reusing
  immutable SQL and key bytes within one worker, with a fresh database
  per test. This cannot reuse a live policy decision, audit or model call.
  For the separate SQLite handoff trial, [Django's worker copy](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/django/db/backends/sqlite3/creation.py#L139-L150)
  uses SQLite backup. Its [clone naming control](https://github.com/django/django/blob/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0/tests/backends/sqlite/test_creation.py#L22-L37)
  checks path separation only. I also checked the source file digest after use.
* Containment search, `parametrize pytest separate items ids worksteal`.
  [pytest collection](https://github.com/pytest-dev/pytest/blob/3d10b5148e03eb82b3ee29181dbdc73cf82699e2/src/_pytest/python.py#L478-L496)
  creates individual functions named by parameter ID.
  [The control](https://github.com/pytest-dev/pytest/blob/3d10b5148e03eb82b3ee29181dbdc73cf82699e2/testing/python/metafunc.py#L1305-L1327)
  reports the passing and failing parameters separately. This can give
  setup and delivery independent deadlines. [The xdist scheduler](https://github.com/pytest-dev/pytest-xdist/blob/1e3e4dc16523c8a8f6c67d95a950166420718c99/src/xdist/scheduler/worksteal.py#L196-L249)
  can move pending indices to another worker.
  [Its two-worker test](https://github.com/pytest-dev/pytest-xdist/blob/1e3e4dc16523c8a8f6c67d95a950166420718c99/testing/test_dsession.py#L322-L351)
  demonstrates redistribution. A duration guarantee based on two items
  staying together would fail when a worker starts with the delivery item.
  A cold run must still have the full inputs and run the same checks.

### Adopted containment under [ruling 184](https://github.com/FBAMBOO/eaief-product/pull/86#issuecomment-7671063510)

**Trigger and raw timings.** Complete local items took 35 to 52 seconds
under coverage. The largest observed hosted factor for an unchanged
item was 1.58. At that factor a 52-second item would take about 82
seconds, beyond a 60-second process timeout. Splitting the job reduces
total work per runner while leaving the duration of one item intact.
[Issue #88](https://github.com/FBAMBOO/eaief-product/issues/88) tracks
the cost of repeated governed operations and live reads. The setup
experiments above remain discarded.

**Containment search.** I followed up the earlier fixture and scheduler
searches with `pytest faulthandler_exit_on_timeout override`.
[pytest 9.2.0](https://github.com/pytest-dev/pytest/blob/9.2.0/src/_pytest/faulthandler.py#L89-L101)
arms the timer around the item protocol, passes the exit flag to
Python and cancels the timer on return. Its
[subprocess test](https://github.com/pytest-dev/pytest/blob/9.2.0/testing/test_faulthandler.py#L143-L172)
distinguishes process exit from a dump followed by continued execution.
The timer bounds a stall. It cannot identify an expensive policy read
or make a valid case faster.

**Raw control.** With the project settings, coverage enabled and a
four-second blocking wait, a one-second override printed a traceback at
the wait and ended pytest with status 1. The identical item with a
ten-second override reported `1 passed in 4.34s` and status 0.

**Delivered result.** The interrupted item never wrote its completion
marker. The positive control wrote it once. Both CI families now pass
`-o faulthandler_timeout=150` only for workflow-scenarios, workflow-human,
workflow-s1 and workflow-s2. Removing the shared PostgreSQL override of
300 seconds returns its other parts to the project default of 60 seconds.
Exit on timeout remains enabled. No job deadline changed. Before a push,
each complete scenario item must take at most 60 seconds locally, and
each kit or resume item at most 30 seconds, with two workers and coverage.

## Open human steps, creator access and stage ownership (185.6a–f)

On 2189a22, dropping one check at a time left the SQLite suite green. In
particular, reporting an open review as runnable let an early drive expire
it and publish a partial task. An unanswered, unexpired step must stay open.
These are faults injected into otherwise valid requests. A later refusal can
hide an earlier missing check.

* Failure search, `mutation testing conditional false boolean operators`.
  [mutmut's conditional mutator](https://github.com/boxed/mutmut/blob/7b16732c005e25e786cc3d47594a2b0da6c333bd/src/mutmut/mutation/mutators.py#L290-L308)
  forces the grouped expression down one branch. Its
  [Boolean cases](https://github.com/boxed/mutmut/blob/7b16732c005e25e786cc3d47594a2b0da6c333bd/tests/mutation/test_mutation.py#L296-L299)
  change one operator. We forced the named branch or removed one operand
  in a separate source copy and checked byte equality after restoration.
  Changing the shared predicate alone cannot exercise the second caller
  when the first assertion already fails.
* Containment search, `pytest raises exact match message`.
  [pytest's matcher](https://github.com/pytest-dev/pytest/blob/25a8658c901c5534760a287e03e43b165513b27d/src/_pytest/raises.py#L474-L490)
  and [exact-message test](https://github.com/pytest-dev/pytest/blob/25a8658c901c5534760a287e03e43b165513b27d/testing/python/raises.py#L326-L339)
  distinguish refusal reasons. Matching an exception cannot prove no write.
  We also read the task, human step or lease, then drive the authorized path.
  The first fixture left its own synthetic lease held after a refused resume.
  That made the next acquisition report an occupied resource. Explicitly
  releasing that test lease between actors preserves both ownership checks.

| Trial | Raw result with the fault, both stores combined | Result at the restored boundary |
|---|---|---|
| F2 and resume alone | 8 and 4 missing conflict failures | Requester and coordinator cannot advance an open review or clarification. The task and question stay unchanged. Answer and expiry both permit progress. |
| F7 | 2 missing digest refusals | A changed digest creates no step. The original opens a review. |
| F8 on task and operation | 2 failures for each reader | Another permitted principal gets the same problem as for a missing record. The creator reads both. |
| F9 | 2 missing conflicts | The incompatible engine obtains no lease. The compatible one can proceed. |
| F10 | 2 failures at a later planner check | The foreign holder is rejected by the run check. The owner completes the settled round. |
| F11 | 2 failed, 2 passed | An unevaluated report blocks with `unassessed`. An assessed block still has no transition reason. |

**A real difference in operation errors.** On both stores a missing operation
returned “Revision unavailable.” while an inaccessible one returned
“Operation unavailable.” Both were 404. The full problem must be identical.
For the failure search, `get_object_or_404 DoesNotExist queryset`,
[Django's scoped lookup](https://github.com/django/django/blob/56b3b1bf02099ec86c6a4ef7ed17dd674689cedd/django/shortcuts.py#L81-L108)
translates only the model-specific miss. Its
[restricted and successful lookups](https://github.com/django/django/blob/56b3b1bf02099ec86c6a4ef7ed17dd674689cedd/tests/get_object_or_404/tests.py#L10-L38)
cover presence and absence. Django's text is model-specific. We translated
only a missing operation revision, leaving policy and storage failures intact.
For containment we extended the pytest comparison above to the complete
problem document. Restoring the original detail failed both comparisons.
The focused controls passed 20/20 before and after the nine fault trials.

## Cold PostgreSQL image (185.6g–h)

The first item's session setup could spend its 60-second budget fetching
a missing image. The earlier watchdog investigation above identifies where
setup counts. The image should be fetched before pytest starts. No registry
outage was observed or simulated.

* Failure search, `docker compose pull project services`.
  [Compose](https://github.com/docker/compose/blob/0efe34149d01d05f05f33f176de96509a7eb4a3d/cmd/compose/pull.go#L101-L128)
  resolves the services before requesting images. Its
  [cold and warm test](https://github.com/docker/compose/blob/0efe34149d01d05f05f33f176de96509a7eb4a3d/internal/e2e/pull_test.go#L28-L41)
  performs a separate pull in each state. Here the Compose file is generated
  during setup. Capture that file in the guard and compare the selected image
  to the separate CI pull in each matrix cell.
* Containment reuses the pinned pytest watchdog search in “Item duration
  under two workflow workers”. Fetch errors must stop the job at the pull
  step. A successful pull cannot guarantee a healthy database. The item
  watchdog still applies to startup. The first capture double lacked
  `DEVNULL` used by fixture cleanup. Providing that constant made the
  double exercise real selection and cleanup without running Docker.
* Raw trials removed the pull, moved it after pytest, changed the vector
  tag, changed the major, selected the wrong cell and changed only the
  fixture image. All six broke the guard. The guard and the six restored
  controls passed. No live image pull is claimed by this test.

## Temporal client confirmation

* Failure search, `Temporal client start_workflow reject duplicate`.
  [The 1.38.0 client](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/client/_client.py#L536-L551)
  distinguishes a conflict with a running workflow from reuse of a closed ID.
  [Its client test](https://github.com/temporalio/sdk-python/blob/1.38.0/tests/test_client.py#L114-L148)
  checks rejection after completion. One deterministic address per requester
  and task uses an existing running worker and refuses reuse after closure.
* Containment search, `Temporal workflow query execute_update`.
  [Queries](https://github.com/temporalio/sdk-python/blob/1.38.0/tests/test_client.py#L382-L396)
  return a handler result or report a missing handler.
  [Updates](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/client/_workflow.py#L806-L828)
  wait for completion. The host must validate workflow state, signal keys
  and lease ownership. The adapter requires an answer bound to the command
  fingerprint and run. It declares no checkpoint, lease or timer capability.
* Raw offline trial T1 accepted a mismatched fingerprint when the comparison
  was removed. The test failed once. With the check restored it passed and
  returned the matching operation, refused the unrelated answer and withheld
  a private error. The double does not establish durability on a real server.

## Assessment before queueing (175.17, 185.6i)

An approval needs a persisted decision about the admitted intent. The old
simulator obtained that decision from a queued execution. A task asking for
approval must have no execution yet. The broker now exposes an assessment
that uses the normal admission, route and submission-risk calculation. It
does not send or reserve the effect. The submit path still checks authority
and consumes approval independently.

The first queue-fence trial raised a storage conflict in the writer. On
both stores, letting that exception escape the publication callback turned
the caller's answer into a policy denial. The caller needs a storage conflict
and the audit needs the refused publication. These are separate outcomes.

* Failure search, `django catch IntegrityError around inner atomic`.
  [Django's transaction exit](https://github.com/django/django/blob/56b3b1bf02099ec86c6a4ef7ed17dd674689cedd/django/db/transaction.py#L285-L307)
  confines a nested rollback to a savepoint.
  [Its test](https://github.com/django/django/blob/56b3b1bf02099ec86c6a4ef7ed17dd674689cedd/tests/transactions/tests.py#L89-L106)
  keeps the outer row. A database rollback alone cannot choose an EAIEF
  problem code.
* Containment search, `SQLAlchemy nested transaction rollback continue`.
  [SQLAlchemy's nested close](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_45/lib/sqlalchemy/engine/base.py#L2836-L2854)
  rolls back the active savepoint and releases its ownership.
  [The nested rollback test](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_45/test/orm/test_transaction.py#L1873-L1891)
  succeeds on a later insert. We catch only a fence conflict outside the
  savepoint, return refusal detail for the audit, and raise the conflict
  after the decision commits. Fresh submission authorization stays mandatory.
* Raw trials on SQLite and PostgreSQL 19 bypassed the fence (Q1) and
  replaced assessment with queue creation (Q2). Each caused two failures.
  With both edits restored, both tests passed. A permitted assessment
  returned the computed risk, a bound request reached pending, and an
  invalid fence returned the typed conflict without a new execution.

## Action submission, ballot expiry and audit identity (185.6i)

### Inputs and delivery

The first SQLite run reused a negative answer script for both effect
positives. The embedded task produced two sends per run, including
`Contradiction` where the stored observation supports `X`. The task
correctly returned partial in both. A third case tried to expire the
ballot at the task deadline and did not reach the new ballot. A vote
deadline cannot extend the task deadline.

* Failure search, `canonical_json proposition.value contradicted` in
  [EAIEF's stored-value verifier](https://github.com/FBAMBOO/eaief-product/blob/d2b2d0312558e40bfcbfc85e7ad6851d89ca4114/src/eaief/services/verification/verifiers.py#L125-L143).
  It compares the actual conclusion at the requested scope. Success of
  an unrelated effect supplies no support for the statement.
* Containment search, `material_claims_supported answer_withheld` in the
  [delivery gate](https://github.com/FBAMBOO/eaief-product/blob/d2b2d0312558e40bfcbfc85e7ad6851d89ca4114/src/eaief/services/verification/gate.py#L132-L141).
  Its [S1 control](https://github.com/FBAMBOO/eaief-product/blob/d2b2d0312558e40bfcbfc85e7ad6851d89ca4114/tests/acceptance/test_s1_verification.py#L90-L103)
  checks the record and the caller separately. A withheld answer says
  nothing about whether a submission happened.
* For the clock boundary, the two durable-timer searches above apply.
  DBOS keeps the original wake time and Temporal tests the active timer.
  Neither decides the relative lifetime of a task and an EAIEF ballot.

Only the synthetic action positives now supply the supported value.
The approval fixture uses a 120-second ballot and advances by 121
seconds while the task remains current. The six controls on both
stores passed. Each positive had one verified effect and a released
answer. Expiry opened a different request with the first step expired
and zero executions. The negative answer path remains in the suite.

### Exact journal and audit correspondence

The unchanged S4 oracle then found four missing exact matches across the
two stores. At the queued point, decision, timestamp, detail and fence
agreed. The audit also held the coordinator and run, while the journal
did not. The tasks had completed and the observations were present.
The independent evidence check still refused the result.

* Failure search, `logging instrumentor inject trace context`.
  [OpenTelemetry Python's record factory](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/f591f054f9db7cde2e5508f430615ff04191d199/instrumentation/opentelemetry-instrumentation-logging/src/opentelemetry/instrumentation/logging/__init__.py#L132-L158)
  derives correlation fields when a record is created.
  [The test](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/f591f054f9db7cde2e5508f430615ff04191d199/instrumentation/opentelemetry-instrumentation-logging/tests/test_logging.py#L80-L94)
  checks both identifiers. Ambient logging context cannot grant authority.
* Containment search, `structlog merge_contextvars test_bind`.
  [structlog merges selected values](https://github.com/hynek/structlog/blob/c0ef9e09e7a536cae65e33c1ac1c8b4e6a6f7511/src/structlog/contextvars.py#L77-L92)
  and [checks the whole event](https://github.com/hynek/structlog/blob/c0ef9e09e7a536cae65e33c1ac1c8b4e6a6f7511/tests/test_contextvars.py#L35-L47).
  Preserving a caller-supplied identifier would be unsafe here.

The journal now includes the same two fields from the trusted continuation
as the audit. Ordinary requests contribute no extra fields. The exact
comparison stays in place. Both the unmodified S4 key and the independent
transaction trace must agree before a positive passes.

### A closed ballot still leaves a task deadline

In the first five refusal cases on each store the task was blocked as
expected. The next assertion failed ten times. It expected the waiting
reference to be empty. That test conflated a closed ballot with the
absence of all deadlines.

* Failure search, `waiting=timer.target TaskState.BLOCKED`.
  [The local driver at checkpoint 2](https://github.com/FBAMBOO/eaief-product/blob/2189a22517fe414338886c43bcb7053581c483e0/src/eaief/adapters/workflow/local.py#L624-L661)
  stores the checkpoint as the target for a blocked task and exposes it
  as the waiting reference. Its [deadline control](https://github.com/FBAMBOO/eaief-product/blob/2189a22517fe414338886c43bcb7053581c483e0/tests/integration/test_workflow_limits.py#L153-L164)
  advances the clock to that deadline. This does not prove a ballot closed.
* Containment search, `timer.target stale wake-up`.
  [The matching writer](https://github.com/FBAMBOO/eaief-product/blob/2189a22517fe414338886c43bcb7053581c483e0/src/eaief/adapters/workflow/records.py#L152-L159)
  checks the run and target before consuming a pending timer.
  [The clarification control](https://github.com/FBAMBOO/eaief-product/blob/2189a22517fe414338886c43bcb7053581c483e0/tests/integration/test_workflow_human.py#L221-L242)
  checks the separate closed human record. It does not decide the
  approval service's state.

The new assertion resolves the sole pending deadline to a RUN-15
checkpoint in the same run. Separate assertions cover the approval
request, the closed human step, zero execution rows, zero calls and
zero effects. The existing clarification and deadline tests are unchanged.

All ten cases passed with that distinction. Both stores recorded
expiration after no votes, one vote, self approval and the late vote.
The veto recorded a rejection and an answered step. In each case
the task was blocked with no execution, simulator call or effect.

### Additional controls

The branch and containment searches in the open human steps entry
also apply to the action tests. In isolated copies the approval bypass
failed before submission, the lost replan left a blocked task, the
wrong minimum broke the hybrid refusal, and treating an unconditional
permit as a ballot produced an invalid-value failure. Each was detected
on both stores. The clean controls gave a single effect for each
permitted action, a fresh ballot on replan, and no execution on a
control-mode refusal. Removing the action module from the import guard
let the bad import through. Restoring its path caught the Tool import
and accepted the broker.

The embedded quick start reuses a prepared tenant and idempotent
creation request. The repository's storage guide test provides the
pattern for running the Python fence verbatim. With the run call
removed the returned task was still received on both stores. With the
original code restored both completed with one model observation
and the exact supported answer. Ruff flagged the first draft's long
function signature. Formatting the Markdown fence and running its
actual contents checked both formatting and behaviour.

### Clarification lost its resume in the test helper

The full workflow-human selection at `b36acb7` had two failures and
38 passes in 520.19 seconds. On each store the S2 answer was accepted,
but the test compared the pre-answer operation (`running`) to
`completed`. The trace stopped at RUN-11. The test setup for the new
unassessed case had been inserted at both engine constructors. The
second insertion put the existing resume behind an unrelated condition.

* Failure search, `str.replace maxcount`.
  [CPython](https://github.com/python/cpython/blob/4f8bb3947cfbc20f970ff9d9531e1132a9e95396/Objects/unicodeobject.c#L10351-L10356)
  replaces all matches by default. [The controls](https://github.com/python/cpython/blob/4f8bb3947cfbc20f970ff9d9531e1132a9e95396/Lib/test/string_tests.py#L627-L641)
  show limited and unlimited replacement. A count alone cannot name
  the correct constructor. The repair matched only the block beside
  the resume and checked there was exactly one such block.
* Containment search, `pytest parametrize multiple ids`.
  [pytest](https://github.com/pytest-dev/pytest/blob/3d10b5148e03eb82b3ee29181dbdc73cf82699e2/src/_pytest/python.py#L1386-L1400)
  preserves each parameter combination and
  [checks their identifiers](https://github.com/pytest-dev/pytest/blob/3d10b5148e03eb82b3ee29181dbdc73cf82699e2/testing/python/metafunc.py#L207-L217).
  A focused selection can miss another user of a shared helper. Run
  the entire human part and check the separate unassessed case too.

The repair restores the S2 control flow from checkpoint 2. Its positive
control requires completed delivery, the revised specification and two
iterations each for RUN-05, RUN-08 and RUN-11. No service or assertion
changed in this repair.

## Action refusal on either side of queue publication (187)

On `216e70f` an approval withdrawn just before queue publication should
leave no execution and a blocked task. A missing ballot at the second
check should withdraw the existing row. With the real workflow on SQLite
and PostgreSQL 19, the raw result was two `StorageConflict` and two
`MissingRecord` failures. Neither call delivered a task disposition.
The malformed proposal control passed twice. The two boundaries require
different records because only one has an execution to cancel.

* Failure search, `savepoint_rollback run_on_commit` in
  [Django 5.2.4](https://github.com/django/django/blob/5.2.4/django/db/backends/base/base.py#L405-L420)
  and [its rollback controls](https://github.com/django/django/blob/5.2.4/tests/transaction_hooks/tests.py#L111-L127).
  Discard work registered within the refused savepoint. This cannot
  undo work committed by an earlier transaction. The broker already
  records a refusal and raises the exact queue callback conflict.
  Only that conflict permits RUN-16 to record the request in place of
  an execution. RUN-17 checks its reference and digest before blocking.
* Containment search, `Request revoked before execute` in
  [Celery 5.5.3](https://github.com/celery/celery/blob/v5.5.3/celery/worker/request.py#L462-L481)
  and [its no-execution test](https://github.com/celery/celery/blob/v5.5.3/t/unit/worker/test_request.py#L649-L653).
  Check authority again after enqueueing. A worker-local revocation
  does not settle a durable execution. On a failed recheck the broker
  withdraws through its own cancellation path, including on a denial,
  missing record or timeout. Failure to confirm withdrawal raises a
  storage conflict before stage publication. The task must remain at
  dispatch in that case. The approved control still requires one
  submission and one verified external effect.

### Untrusted proposal and test record construction

The first negative fixtures attempted to update immutable revisions via
`model_copy`. EAIEF refused the fixture before the intended assessment
or binding check. A broad validation substitution also interrupted
validation publication itself. The fixture must deliver a complete valid
record to the exact consumer while changing the fact under test.

* Failure search, `model_copy update` in
  [Pydantic 2.12.5](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/main.py#L384-L412)
  and [the unchecked-update test](https://github.com/pydantic/pydantic/blob/v2.12.5/tests/test_construction.py#L283-L297).
  Pydantic trusts updates. EAIEF rejects them. Rebuild the record via
  the existing test helper so the content digest is recomputed.
* Containment search, `model_validate_json hide_input` in
  [the same version](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/main.py#L727-L769)
  and [its error controls](https://github.com/pydantic/pydantic/blob/v2.12.5/tests/test_errors.py#L38-L48).
  Hiding a field in a formatted error does not constrain every caller.
  EAIEF already translates the validation failure to a typed problem.
  Let a synthetic, structurally invalid proposal reach RUN-14, observe
  the original input there, and require a failed operation with no
  proposal text in the returned view. The well-formed proposal reaches
  approval and the original validation row passes the same checks.


A second fixture sent a generic revision address as the previous plan.
Strict decoding rejected its kind on both stores. The engine refused
to end an executing task. The same validation research applies. The
successor now carries a typed plan reference. With the correct link,
a successor before the second check causes withdrawal. A successor
at submission produces the keyed pre-submit refusal.

### Reconstructing the refusal

The first reconstruction read the policy revision repository for
committed workflow changes. All six refusal checks failed at the audit
count. Both withdrawal controls passed. There are two different writes.

* Failure search, `change_record committed` in
  [the policy writer](https://github.com/FBAMBOO/eaief-product/blob/d2b2d0312558e40bfcbfc85e7ad6851d89ca4114/src/eaief/services/policy/enforcement.py#L897-L918)
  and [the activation test](https://github.com/FBAMBOO/eaief-product/blob/d2b2d0312558e40bfcbfc85e7ad6851d89ca4114/tests/integration/test_policy_enforcement.py#L100-L116).
  Committed notifications live in the chain. A list of authorization
  revisions omits those notifications. A refusal in the queue callback
  is a detail of the original submission decision.
* Containment search, `audit_entries missing committed audit` in
  [the S4 checker](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/oracles/actions.py#L195-L206)
  and [its journal check](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/oracles/actions.py#L90-L106).
  Verify the chain, then require a matching entry. An execution journal
  cannot show a request refused before that journal existed. For both
  stages the new checker resolves the exact task revisions, checkpoint
  links, audit entries and outbox transitions. It distinguishes a
  request without an execution from a cancelled or refused execution.

### Recovering a delayed reply and constructing a correction

On the first 34 additional task/store cases, 28 passed. The two
correction cases and the delayed reply failed on both stores. The
former changed the idempotency key of an already admitted action while
retaining its digest. The latter expected the RUN-17 conflict although
the instrument advanced the clock 31 seconds during RUN-16. That also
crossed the 30-second stage deadline. All six attempts refused to end
a task with an outstanding execution.

* Failure search, `action_digest idempotency_key restore` in the
  [admission code](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/src/eaief/services/planning/intents.py#L27-L46)
  and [the S4 script](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/acceptance/test_s4_actions.py#L149-L168).
  Start from the unadmitted request when constructing a new intent.
  Recomputing the revision digest alone cannot update the digest of the
  nine action fields. The same script and
  [instrument](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/simulators/actions/__init__.py#L88-L96)
  show why an on-time broker observation and a timely workflow
  checkpoint are separate facts.
* Containment search, `Reconcile outstanding stage_seconds` in
  [the workflow refusal](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/src/eaief/adapters/workflow/records.py#L157-L164)
  and [the independent readback control](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/integration/test_execution_recovery.py#L30-L56).
  A stage rollback cannot undo an external effect. Require the absence
  of the late checkpoint, an executing task and the unknown execution.
  Reconcile the same execution with a fresh broker and count submissions
  again after resuming. The ordinary lost-reply control requires the
  RUN-17 refusal. The delayed case requires the earlier RUN-16 refusal.
  Neither changes a timeout or accepts a second submission.

The two delayed-case controls passed
after their clock-specific assertions were in place. Correcting the source intent alone left all four correction
cells failing. The test interception covered the child submission
as well as the parent. The [broker's compensation path](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/src/eaief/services/execution/broker.py#L1576-L1585)
calls the same submit method. Restore the original method before
requesting the correction. The unchanged [S4 oracle](https://github.com/FBAMBOO/eaief-product/blob/216e70f6de4e9b05f1b3994509c1586e2db28ee9/tests/oracles/actions.py#L213-L229)
verifies both parent and child using their distinct keys and receipt
chains. A verified parent alone cannot establish a verified correction.

### Controls and fault isolation

The paired mutation searches recorded under the open human steps apply
here too. The extra controls distinguish false permission from a refused
request at a prior layer. Each isolated source copy was restored byte
for byte. Fourteen changes covering eleven rows gave 30 failing cells,
including both replan checks when both limits were suppressed. See the
[action matrix](wp-13-action-mutations.md) for the retained tests.

## Recovering the short workflow and checking completed histories (188.2)

The checkpoint and lease searches above apply to the gap after publication.
The earlier process-death test stopped after the replacement's first step.
The new kit control stops the writer with SIGKILL after each of scope, assess
and finish. The replacement process has the database and run reference.
It must execute exactly the suffix, including no work after the final
commit. The comparison with a separate uninterrupted run covers the prompt,
specification, state path, stage outcomes and result status. Generated
identifiers and timestamps differ across runs. These three stages exercise
the local adapter. The RUN registry and the broker submission window require
their own kill cases.

### Where reconstruction failed

* The first check of the positive statement in case 041 raised a missing-key
  error for a context package. I expected every output to have a generic
  revision row. Searches for the write and read paths in
  [context storage](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/adapters/storage/context.py#L90-L137)
  and [delivery storage](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/adapters/storage/delivery.py#L66-L79)
  found separate tables. A search for consumers found the
  [claim trace](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/oracles/s1_trace.py#L37-L69)
  and [exact revision checks](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/integration/test_context_reference_indexes.py#L48-L66).
  Read those types through their own ports and compare the checkpoint
  digest. Erased content cannot provide this control. The same 041 case and
  the earlier S2 case passed with the revised checker.
* The next check expected one measured call. The withheld statement and
  later S2 model case both failed. A search for observed usage found
  [the settlement rule](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/services/budget/accounting.py#L295-L326).
  A separate search for the reference balance found the
  [independent sum](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/oracles/budget.py#L37-L40)
  and [settlement controls](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/integration/test_budget_ledger.py#L125-L141).
  Both raw records had a bound of one and unknown usage. Count the booked
  bound when usage is unknown and verify the stored counters. The charged
  amount remains one. Both original cases and the approved action passed.
  A booked bound does not prove how much a provider used.

### Detecting missing and duplicate records

On SQLite and PostgreSQL 19, a missing checkpoint, an omitted transition
event, a duplicate transition event with a distinct identifier and a
missing event reference each failed the history check. The uninterrupted
control and recovered run passed before and after each change. The initial
duplicate trial used an [unsupported copy update](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/model/base.py#L127-L131).
Its validation error did not count. Searching for [validated test changes](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/storage/examples.py#L71-L74)
and [outbox insertion](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/adapters/storage/outbox.py#L53-L66)
showed how to append a second valid event. Comparing counts against task
history caught the extra event on both stores. Matching identifiers alone
would miss it.

## Queue recovery and proposal validation (189.4 and 189.5)

The two searches for queue publication under 187 apply here. I also searched
the GitHub source at the accepted head for the two exception paths and
their nearest executable controls.

* Cause. [A failed withdrawal](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/services/execution/broker.py#L379-L395)
  raises a new error. [The receiver](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/services/task_actions.py#L447-L478)
  distinguishes the original refusal by identity and checks the deadline.
  The earlier [broker replay control](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/integration/test_workflow_actions.py#L76-L101)
  never observes a task's cursor.
* Containment. The [controlled expiry example](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/workflow/submission.py#L52-L75)
  advances the clock at broker entry, too late for the second engine check.
  Moving the advance to just after queue publication distinguishes a withdrawn
  row from a later failed submission. [Stored evidence](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/oracles/workflow.py#L12-L39)
  and the simulator together distinguish the two refusals from success. See
  [the mutation results](wp-13-action-mutations.md#queue-withdrawal-and-expiry-under-ruling-1894).

The first malformed-proposal check expected an empty validation repository.
Both stores failed, with six records already present before the planner
ran and the same six afterwards. A search for [plan creation and validation](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/src/eaief/services/task_actions.py#L117-L176)
shows parsing precedes both operations. The [input scene](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/workflow/scenes.py#L113-L149)
already ingests and validates unrelated records. Searching for exact before
and after controls found [the broker assessment test](https://github.com/FBAMBOO/eaief-product/blob/b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2/tests/integration/test_workflow_actions.py#L30-L74).
Comparing the entire validation collection catches changes as well as new
records. The corrected test requires no plan validation at entry, no change
to any validation and no plan or execution request at exit. Both stores
retained the raw observation. Both returned only the typed failure without
proposal text. A valid proposal still completed on each store.

## Losing a process in the full pipeline (192)

The earlier kit stops checked a three-stage stand-in. They could not show
whether resuming a real task re-entered a completed service or repeated
a broker submission. Two source searches in FBAMBOO/eaief-product at
`b1216a92c2b4c56d71cbc3cab5b7e3bff8dfa0c2` extended the earlier investigation.

* Failure point. Searching for `_drive`, `_keys`, `committed` and
  `SUBMIT_OBSERVED` led to the publication barrier in
  `adapters/workflow/local.py`, the round journal in
  `services/requirements/enrichment.py`, and the broker in
  `services/execution/broker.py`. The recovery cases in
  `test_workflow_recovery.py` and `test_execution_recovery.py` show how to
  reopen the persisted position. A committed marker cannot reveal a second
  idempotent call, so each fresh child reports service entry and fence before
  doing the work. A process dies by SIGKILL at the chosen stop.
* Containment. Searching for `checkpoint`, `fence`, `effect_count` and
  `submit` led to the process tests and `tests/oracles/actions.py`.
  A unique effect can hide a repeated transmission. Check the instrument's
  actual submission count as well as effects, checkpoints, events, accounts
  and the task history. Compare each final digest to the same independent
  script key as the uninterrupted run on that store. This covers the
  synthetic instrument and its journal only.

RUN-01 and RUN-02 share one transaction in `services/task_intake.py`.
Killing immediately after the first write rolls it back, so a fresh process
repeats intake and commits both records. There is no standalone RUN-01
position to resume. RUN-06, RUN-07, RUN-09 and RUN-10 run inside RUN-08.
The live retrieval script also kills after discovery, planning, reading
the result references and evaluating the evidence. The last durable
workflow position stays at RUN-05 until RUN-08 publishes. The interrupted
and uninterrupted runs must each show one retrieval and one charge.

The [fault table](wp-13-action-mutations.md#full-pipeline-interruptions-under-ruling-192)
records the rejected results. Each fault caused exactly two failures and
left two uninterrupted controls green. Both unchanged selections passed
eight of eight. No service or driver change was needed.

## Local follow-up to ruling 192, checkpoint 3b-2b

The following investigations use FBAMBOO/eaief-product at
`041a1d69beb948fbc7488800f1deace5c38a5490` unless indicated.
The evidence archive separates failed probes, restored controls and JUnit
records from the conclusions. These observations cover the local follow-up.

### Cancellation and deadline while an execution is outstanding

* Failure search (`cancel`, `stop`, `deadline`, `OperationTimeout`).
  In `adapters/workflow/local.py`, cancellation withdraws the run and
  the deadline path supplies a failure to the writer. In
  `adapters/workflow/records.py`, `Changes.stop` protects executing and
  cancel-requested tasks. A legal edge alone does not establish that a
  task in reconciliation has settled. The ordinary deadline cases in
  `tests/integration/test_workflow_limits.py` exercise store-only steps.
* Containment search (`disposition`, `compensation`, `RECONCILING`).
  The disposition read in `services/execution/broker.py` and the
  compensation cases in `tests/integration/test_execution_recovery.py`
  distinguish a parent from its corrective child. A verified parent
  may have a child whose effect is unknown. The S4 outcome driver
  demonstrates this with an unresolved child and a validating task.
  The broker must still adjudicate disposition. The local stop check
  inspects the indexed predecessor in the same transaction, including
  its digest, run and iteration. It withholds termination in reconciliation
  and while the pending predecessor carries an execution output.
  This is deliberately conservative until the disposition stage commits.
  It neither resolves a child nor authorises another submission.

Raw results on SQLite and PostgreSQL 19. In `cancel-original`, a
different effect and a lost correction reply both produced a cancelled
operation and task, four failures and four controls passing. In
`deadline-original`, after advancing past the deadline all four refusal
checks failed and both ordinary controls passed. The first immediate
retry of completed compensation hit the existing lease. Using the
injected clock to advance 61 seconds exposed the actual RUN-17 refusal
on both stores. The known lease and disposition checks apply at
different points. No real delay or retry policy changed.

Delivered results. The same cancellation and deadline calls now
refuse and the full stored view remains equal. Ordinary cancellation
and store-only deadlines still proceed. The completed correction has
a confirmed broker disposition but still cannot release a task result.
The post-compensation outcome and the transition to a new plan after
an effect mismatch need a decision. The expiry path independently
checks consecutive revisions of one plan, the predecessor link, separate
approval requests, distinct intent digests and exhaustion of the bound.

### Validation subprocess and signal test setup

* Failure search (`intermediate`, `stale`, `validation`).
  The child in `tests/workflow/worker.py` used the short kit pipeline for
  cancellation while `test_workflow_processes.py` created a five-stage
  validation pipeline. After checking the pipeline identity the child
  exited with stale status on each store. The run had 16 passes and
  two failures. The worker now constructs the parent's validation
  pipeline for this one operation.
* Containment search (`pipeline_digest`, `cancel`).
  The existing admission checks in `adapters/workflow/local.py` compare
  immutable pipeline identities. A different pipeline cannot reliably
  name the predecessor. Keep that check and the original SIGKILL,
  rollback and successful two-edge checks. Both worker cells then passed.
* Signal probe failure search (`local`, `Factory`, `read`).
  The package `adapters/workflow/__init__.py` exports a factory under
  the name local, as exercised by `test_workflow_engine.py`. Addressing
  the module through that export raised AttributeError in two cells,
  with six passes. The test now resolves the installed class's module.
  The containment search for `import_module` in `test_layers.py` shows
  why the injection stays in test code. Eight controls passed before
  and after the four individual faults, each caught on both stores.

### Refusal survey accounting

The search for `teardown` and `cnt_double_fail_tests` in
pytest-dev/pytest 9.2.0, `src/_pytest/junitxml.py`, explains why a
shutdown failure plus a teardown error produces two reports for one
test. The search for `testcase`, `failure` and `error` in
`tools/check_postgres_run.py` and `tests/contract/test_postgres_evidence.py`
shows how the checker rejects unsuccessful items. Keep both records
and count unique failing test identities, without counting a teardown
error alone as detection. The call failure was present. The 40 isolated
changes with witnessed predicates were all caught, with 98 unchanged
controls passing on each side. The unwitnessed sites remain open.
The site addresses refer to the pre-correction version of the driver.

The first combined selection wrapper returned 1 despite two clean
64-item JUnit reports. The wrapper cause is unconfirmed. A fresh run
captured each launcher exit separately. With coverage, both SQLite
plus PostgreSQL 14 and SQLite plus PostgreSQL 19 selections returned
zero with 64 passes each. These focused checks do not qualify as the
full publication gate.

## RUN-17 after compensation, ruling 193.3

This is a local diagnostic against FBAMBOO/eaief-product at
`f477772dd61e32dd528db7acff01cb5f4a31a328`. The experiment used a
separate copy. It made no change to the branch's workflow writer.

### Trigger and expected result

A real S4 mismatched effect left the task reconciling. The broker
subsequently verified the corrective child and recorded the original
as compensated. With plan revision 1 and one replan available, the
required result is two committed task edges through validating to
enriching, two events, a single RUN-17 checkpoint, and a return to
RUN-05. No result of the first plan may be delivered.

### Failure and containment

* Failure search. For `Advance`, `replan`, `after_answer` and
  `transition`, compare `ports/workflow.py`, `services/task_actions.py`
  and `adapters/workflow/local.py` under `src/eaief`. The approval
  expiry path has a direct edge to enriching. The task state machine
  has no corresponding edge from reconciling. The success path of
  `Local._step` validates a single destination and moves there once.
  Its replan check then requires the task already to be enriching.
  The current replan flag selects a cursor and cannot take a second edge.
* Containment search. For `intermediate`, `compensated`, `disposition`
  and `reconciling`, compare the execution broker, `Changes.move` and
  `Changes.stop` in the local workflow adapter, and the two-edge
  interruption tests in `tests/integration/test_workflow_processes.py`.
  The broker checks a linked child's receipt. The writer records the
  edge and its outbox event together. The stop helper targets only
  cancellation and failure, so it cannot implement this successful
  replan. The transaction and recovery research above applies here,
  including Django at `9e7cc2b628fe8fd3895986af9b7fc9525034c1b0`
  and DBOS at `d4418f43ce306b8538d2f45772f19480c263977d`.
  Neither specifies the admissible task transition or proves broker
  settlement. Check both in this application.

### Observations and decision

The probe supplied the proposed RUN-17 result at the service boundary
after reading real compensation records. It did not exercise a new
production disposition policy. On SQLite and PostgreSQL 19, choosing
enriching directly caused the undeclared edge to enter the failure
path. The pending guard then raised StorageConflict. Choosing validating
raised InvalidValue at the replan check. Both left zero new task edges,
zero events and no RUN-17 checkpoint. Both stores accepted a blocked
result and the unmodified verified-action control. Four cases failed
and four passed. Neither failed probe published an outcome or delivery.

The isolated alternative used the existing validating target plus
the replan flag. Only for RUN-17 from reconciling, after checking the
dispatch and the stored compensated execution and digest, it included
that reference in the audit and made a second move to enriching before
the existing cursor check. Six cases passed across the two stores.
A worker killed between moves left all six task revisions, six outbox
records and twelve checkpoints unchanged. A fresh fence advanced from
13 to 14 and the two events appeared once each. That trial and the
verified controls passed four cases. This proves the write boundary
only. It does not prove revision 2, approval, further submission or
final delivery. Changing how a successful Advance is applied needs
an Architect decision under the assignment's stop condition.

### Probe corrections

The first scratch export omitted the S1 claims and S4 cases. The source
search in `test_s4_actions.py`, `test_s1_verification.py` and the S1
oracle located their dataset roots. A search of tools and contract
checks found no substitute for those fixtures. The run had two failures
and two collection errors. Restoring both datasets from the same commit
and comparing their bytes allowed collection and the positive controls.
The first readback also tried to read outbox events as ordinary
revisions. That run had six failures and two passes. The search in
`adapters/storage/records.py` and `adapters/storage/outbox.py` showed
the two stores are distinct. Use the tenant and subject filter and
edge reconstruction from `tests/oracles/workflow_history.py`. That
correction removed both readback failures. The four failures above
remained. Keep the earlier raw output separate from the diagnostic.

### Interruptions item ceiling

In the whole PostgreSQL 19 selection, two workers with coverage,
`test_resume_full_pipeline[asyncio-postgres-RUN-13]` passed in 79.525 s,
above the 75 s publication ceiling. The original JUnit file records
only the total. The analogous PostgreSQL 14 item took 48.420 s.
All 19 items passed on each major. The item must still be reported.

* Failure search at the same revision, `SEGMENTS` and `ROUTE`.
  The registry-derived partition in `test_workflow_interruptions.py`
  gives this item four fresh processes at RUN-13 through RUN-16,
  then one for the suffix. The total alone cannot attribute a delay
  to any one process or to the instrument.
* Containment search, `expected`, `entered` and `chain` in
  `tests/workflow/interruptions.py` and `tests/workflow/restart.py`.
  Each freshly entered stage must match the expected sequence, the
  last checkpoint must carry the killed worker's fence, and the
  final digest and effect counts must match. Keep those controls, the
  existing segments and the watchdog. The watchdog does not enforce
  the separate local publication ceiling.

A separate instrumented run over the same selection passed all 19.
Setup took 0.969 s, call 42.152 s, teardown 0.100 s, total 43.221 s
for that item. The new intake history check took 0.021 s in this run.
The first delay was not reproduced and its cause remains unknown.
The original overrun remains a stop under 186.3. No production timing
change, regrouping or timeout change was applied.

## Settlement configuration and restart controls (195)

The two searches below extend the process-loss and transaction investigations
above. Both use FBAMBOO/eaief-product at
`68e16eca1989d979302d56ed9d849ebc48843967`.

### Dispatch and settlement

* Failure point. Searching for `RUN-16`, `RUN-17` and `dispatch_status` found
  service-specific names in the generic writer and storage reader. The import
  checks could not detect this dependency. The driver already reads the
  configured `after_answer` and `resume_question` from each Stage. The engine
  can likewise name the prepared dispatch on the Stage that settles it.
  Including this optional declaration in the pipeline digest keeps a different
  binding from taking over existing work. Undeclared pipelines keep their old
  digest. A pipeline that adds the declaration needs its matching worker.
* Containment. Searching for `InvalidValue`, `replan` and the atomic kill
  case showed that checking an illegal state transition inside the failure
  classifier can turn a bad replan into a failed task. Check the shape outside
  that classifier, compare the declared predecessor to the stored checkpoint
  and recheck the settlement in the transaction. The generic pipeline and a
  malformed, timed replan at a real settlement both have rollback controls.
  The syntax guard checks literal names, not computed strings. A first
  representation of the digest tag used an inferred dictionary that strict
  mypy rejected. A tagged string, like the other optional flags, type-checks.

### A claim after a committed stop

* Failure point. Searching for `acquire`, `release` and `committed` showed
  that TaskIntake.begin releases its lease with the intake transaction and
  Local._step releases its lease before the committed barrier. No passage
  of time is needed to replace a released lease. Removing the clock advance
  was therefore invisible to the earlier committed-stop test.
* Containment. The lease implementation in `adapters/storage/coordination.py`
  refuses every live claim, including another request from the same holder.
  The workflow process tests and lease tests use distinct owners and fences.
  Keep the SIGKILL at its original barrier. After a nonterminal commit, verify
  there is no current lease, acquire a real successor lease and leave it live.
  A contender must fail without a new checkpoint. Advance the clock past expiry
  and require the next process to enter with a higher fence. At RUN-02 the
  storage lease is probed directly because intake has yet to publish the task.
  RUN-01 rolled back the run and a terminal stage has no next worker.

### Submission observed before process loss

* Failure point. Searching for `SUBMIT_OBSERVED`, `_status`, `_prepare` and
  `AUTHORIZATIONS` in the execution service showed why relabelling a status
  probe alone does not prove a duplicate call. The transfer gate checks the
  journal point as well as the method. In the isolated mutation, recovery of
  the observed business-completed execution prepares and journals an extra
  submission, dispatches it through the tool and then reconciles normally.
* Containment. The simulator and the independent S4 oracle count submissions
  separately from effects. Check both immediately after reconciliation and
  again after task completion. The original synthetic target deduplicates by
  key. A second trial makes the synthetic target accept duplicate effects.
  Neither observation predicts how any other target implements deduplication.

The [fault rows](wp-13-action-mutations.md#settlement-and-restart-under-ruling-195)
separate those measurements from the restored task results.

#### PostgreSQL part count after the reversal split

The counts below describe that checkpoint. The [current PostgreSQL partitions](development-manual.md#postgresql-partitions)
have 31 parts per cell after the upgrade split in ruling 335.

With the eighth workflow part present, the combined guard run returned
`assert 15 == 14` in `test_postgres_evidence_files_match_matrix_parts`
(1 failed, 86 passed). The 15 distinct parts must each deliver evidence.
Two searches of FBAMBOO/eaief-product at `041a1d6` traced the count and
the indexed collection range in `test_postgres_evidence.py` and
`test_proof_selection.py`, then the expected report and coverage counters
and exact node comparisons. A partition check alone cannot prove that
each actual pytest command collects the intended nodes. Keep the explicit
cardinality and cover all 15 indices. The original guard and all 15
command comparisons passed together (16 passed). The missing-input
trials separately check that loss of evidence is still refused.

## Truncated checkpoint outputs (197.4)

A faulty producer stored a RUN-16 checkpoint with no outputs and bound its
real digest in the workflow stage index. The task was reconciling an effect
mismatch. Read, cancel and advance must report a storage conflict without
changing task or run history, consuming an attempt or publishing a result.

### Point of failure

In FBAMBOO/eaief-product at `26d821d9bee881b2ae3c717e21c31abedccbaea8`,
the searches for `step.outputs`, `_result`, `_pending_disposition`,
`dispatch.outputs` and `Stage failed` trace two consumers. The writer in
`adapters/workflow/local.py` puts the task first. The model in
`model/workflow.py` validates each pair but allows an empty tuple. A matching
fingerprint therefore establishes neither an anchor nor action evidence.
The cancellation path indexed the anchor before checking the shape.
`services/task_runtime.py` checked the index and stage coordinates, then
passed the checkpoint to `ActionSteps.disposition`, which indexed the tail.
The action service and the driver's generic exception handler have different
responsibilities. Rejecting the short row before preparation preserves the
cause without teaching that handler to translate arbitrary indexing errors.

### Point of containment

In the same revision, the parallel search for `dispatch_status`,
`Inconsistent dispatch checkpoint`, `except StorageError` and
`Missing previous stage` found the exact two-output check in
`ports/workflow_storage.py`, the storage-error exits in `Local` and the
rollback assertions in `tests/workflow/reversal.py`. The port already
protected the view but the earlier reads bypassed it. Check the exact shape
in the driver before reading the anchor. Check the minimum evidence count
in the common service reader, including the task anchor. Some producers
also include an observation, a rebuilt context or an approval request.
Requiring the minimum permits those records. The count alone cannot prove
that a well-formed reference belongs to the right action.

### Raw observations

On SQLite and PostgreSQL 19 the original read raised `StorageConflict`.
Cancel raised `IndexError`. Run logged `Stage failed` with
`error=IndexError` and raised an indexing error. A driver-only diagnostic
fixed the first access but left the preparation log. On the branch before
the correction the focused run produced 18 failures and two passes. The
16 function cases accepted the short row and the two run cases raised the
wrong error. At the corrected reader all 20 passed with coverage, including
the two valid unconditional action controls.

### Delivered observations and choice

The original failure released no result. The corrected dispatch case checks
the unchanged reconciling task, run attempt, histories and checkpoints, no
outcome or delivery, and a single original submission. All three paths now
return a conflict without a stage-failure log. The valid action still
completes and releases its result. Keep the two checks because they cover
different entry points. No change to the stage contract or error types.

### Appendix to the refusal survey · stored evidence reads

This scan covers subscripts and pair unpacking in the workflow adapter,
workflow ports and task services at `e653cbc`. The model enforces typed
reference and digest pairs. Counts include the anchor. The reader test is
`test_stage_reader_requires_its_evidence`, run with zero, one short and
the minimum count. The dispatch test is
`test_missing_dispatch_outputs_remain_a_conflict`. Both run on both stores.

| Site | Required evidence | Guard | Test |
|---|---|---|---|
| local.py 281 | dispatch anchor at 0 | exact pair count 2 before anchor equality | dispatch, cancel |
| workflow_storage.py 62 | address and digest at 1 | exact count 2 at 60 | dispatch, read and valid unconditional action |
| workflow_storage.py 66 | task reference at 0 in a refused request | same count and typed pair | test_action_refusal_at_publication |
| task_runtime.py 411 | RUN-08 report at tail | _result requires 3 | reader RUN-08 |
| task_runtime.py 431 | RUN-12 context, RUN-13 observation or context, RUN-18 observation or RUN-19 delivery | _result requires 2, 2, 3 or 2 | reader RUN-12, 13, 18 and 19 |
| task_runtime.py 531 | RUN-14 request at tail | _result requires 4 | reader RUN-14 |
| task_actions.py 423, 426 | RUN-15 admission policy and optional ballot | _result requires 3, typed iteration, explicit policy check | reader RUN-15 and ballot paths |
| task_actions.py 493 | RUN-16 execution or refused request at tail | _result requires 2 before disposition | reader RUN-16 and dispatch, run |

The RUN-16 lookups in task_runtime.py 538 and 690 use the same reader.
No stored inputs or events are indexed or unpacked in this scope. The
writer's in-memory `Advance` and event accumulator are outside this scan.

## Prior execution substituted after a replan (197.6.2)

### Trigger and expected behavior

The synthetic approved action produces an effect mismatch. A verified
compensation settles it, and the next plan revision has a fresh approval,
intent, key and submission. This second submission also produces a mismatch.
At the second dispatch only, a faulty checkpoint producer keeps the current
task anchor and copies the first dispatch's genuine execution reference
and digest. It saves the resulting two-output checkpoint and its matching
index fingerprint. The test changes no reader, broker decision, execution
journal or settlement guard.

The unresolved second action must remain in reconciliation. A corrupt
binding must raise a storage conflict before a RUN-17 commit. The current
action's task revision, outcome and delivery must not change.

### Searches

Both searches use FBAMBOO/eaief-product at
`26d821d9bee881b2ae3c717e21c31abedccbaea8`. The 197.4 output counts
are present in the reproduction. Both outputs exist.

* Point of failure. Searches for `dispatch_status`, `intent.plan`,
  `intent.task`, `plan !=` and `def disposition` lead to the action
  proposal, task preparation, broker disposition and execution reports.
  The proposal binds the request to the plan revision and intent.
  `ActionSteps.disposition` asks the broker about the execution named by
  the dispatch but takes the replan bound from the current command. The
  broker resolves the genuine earlier compensation. It cannot tell which
  workflow iteration the caller meant. Execution reports already compare
  intent, plan and idempotency key to an independent expected row. That
  comparison protects tool results, outside this checkpoint read.
* Point of containment. Searches for `_pending_disposition`, `_ending`,
  `status.settled`, `original.state` and `reverse_mismatch` lead to the
  local writer, the storage projection and `tests/workflow/reversal.py`.
  The writer checks the indexed stage and current task anchor. The port
  checks the selected execution's digest, journal, compensation and
  receipt. These checks agree with each other for the earlier action.
  `second_round` proves fresh admission and keeps the first receipt and
  execution, but does not substitute the earlier pair.

### Raw and delivered observations

The first diagnostic supplied typed reference objects to the canonical
JSON helper and failed in the fixture. Rebuilding the two pairs from the
JSON model dumps reached the real writer. Do not count the fixture errors
as product failures.

With coverage, two workers, SQLite and PostgreSQL 19,
`test_replanned_dispatch_belongs_to_the_current_action` produced two
failures and two passes. Each `previous` case returned without conflict,
advanced RUN-17, and added one task revision from reconciling to blocked.
Both `current` cases raised a conflict and retained the current pending
execution without a new checkpoint or task revision. On all four paths
there was one submission for the second execution, no delivery and no
outcome. The failure is a committed state change despite outstanding work.
This test simulates a bad producer. It does not establish that the normal
writer emits stale evidence.

The four diagnostic items took 138.410–150.394 seconds under concurrent
fault trials. They exceed 120 seconds in this sample. This is not a quiet,
whole-group measurement and cannot qualify the candidate for publication.

### Decision

Stop publication under 197.6.2. The 197.4 guards concern missing outputs
and must not be expanded without a ruling. Proposed next check for 197.6.1:
bind the selected execution to the expected action of the current round
before interpreting its settlement. Compare the exact plan revision, intent
and key against independently stored action evidence in the shared read
path and check the prepared command before broker disposition. Retain
the old receipt as history. No correction to this behavior has been
implemented or independently verified.

## Binding a dispatch to the proposal of its round (198)

### Failure and containment research

The trigger, original two-store result and local code searches are in
[Prior execution substituted after a replan](#prior-execution-substituted-after-a-replan-19762).
Two additional searches looked for independent implementations.

* Point of failure. Searching GitHub for Temporal activity completion,
  scheduled event id, attempt and stale task led to
  [temporalio/temporal v1.26.2, RespondActivityTaskCompleted](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/api/respondactivitytaskcompleted/api.go#L83-L108)
  and [its history tests](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/history_engine_test.go#L2762-L2810).
  The service looks up the scheduled activity in mutable history and
  checks identity and attempt before recording completion. The test
  rejects another completion for an already completed activity. Use
  an independent lookup before interpreting the result. The by-id
  exception in that API would not establish the plan revision here.
* Point of containment. Searching GitHub for Kubernetes storage
  preconditions, UID, resource version and stale delete led to
  [kubernetes/kubernetes v1.31.0, Preconditions.Check](https://github.com/kubernetes/kubernetes/blob/v1.31.0/staging/src/k8s.io/apiserver/pkg/storage/interfaces.go#L118-L160)
  and [RunTestPreconditionalDeleteWithOnlySuggestionPass](https://github.com/kubernetes/kubernetes/blob/v1.31.0/staging/src/k8s.io/apiserver/pkg/storage/testing/store_tests.go#L591-L620).
  The old suggestion can satisfy the check while the stored object
  has changed. Rechecking the stored identity prevents the delete
  and leaves the updated object intact. The test is for a storage
  precondition. It cannot decide which business action or compensation
  belongs to this round.

### Reproduction at 534a09a

Stop the test driver after the second dispatch has committed. The
checkpoint names the first round's execution with its genuine digest
and a matching index fingerprint. Keep the actual reader, broker and
writer. The two endings need separate stores because a successful
ending changes the run. On SQLite and PostgreSQL 19, all four diagnostic
items failed. The task view reported no pending execution. Cancellation
added a cancelled revision with reason cancellation. Deadline expiry
added a failed revision with reason deadline. Neither produced a task
outcome or a delivery. No test shows a normal writer producing the
substitution.

### Adopted change

The configured settlement names both its prepared dispatch and the
earlier prepared proposal. Both declarations enter the pipeline digest.
The service and the driver independently resolve the proposal through
the stage index in their current transaction and check the stored
fingerprint, run, stage and iteration. The proposal tail identifies the
request. Verify its digest and task, then require that request in
`dispatch_status`. The original execution must match its intent, exact
plan revision and key. A refused request must equal that request.
The service checks this before contacting the broker. The query and
fenced writer make the same check before exposing a hold or taking
an edge. The control compares the proposal checkpoint ids observed
in both paths. The broker, Advance, task transitions and contract
vocabulary are unchanged.

### Raw results and delivered results

The corrected targeted run passed 10 cases on SQLite and PostgreSQL 19,
including the four original two-round items. Each stale case refused
advancement before asking the broker, refused the read, cancellation and
deadline, and preserved the task and run histories, operation, attempt
and checkpoints. Each current case identified the second execution
as pending. Both paths retained the second mismatch, with one submission
and no outcome or delivery. These results support the binding check.

The stored-row test exercises the projection without another full
pipeline. The first fixture supplied a string where the execution model
requires its state enum. Using the enum let both stores reach the reader.
These are projection results, with no delivery attempted.

| Stored substitution | Before on each store | After on each store |
|---|---|---|
| Another task's execution in the tenant | Accepted as settled | Conflict |
| Same plan revision, different key | Accepted as settled | Conflict |
| First round's refused request | Accepted as a refusal of the second round | Conflict |
| Compensating child of the first execution | Conflict | Conflict |
| Only the intent changed | Accepted as settled | Conflict |
| Only the plan revision changed | Accepted as settled | Conflict |

The unchanged verified execution still settled and the current refused
request still represented no execution. The old child check remains
necessary even for an otherwise matching proposal.

### Limit of the evidence

The proposal checkpoint is the root of this comparison. Consistent
replacement of the proposal itself together with matching downstream
evidence is outside this correction. From reading
`services/planning/intents.py`, admission checks current plan authority,
intent identity, action content, the key and any existing execution.
The execution broker calls admission and reuses its bound execution
on replay. These checks constrain a new submission and key reuse.
They cannot attest to the history of a consistently rewritten set of
stored records. That substitution was not attempted.

## Accepted clarification with no revision pointer (185.7, stop under 198.6)

### Trigger and expected result

The survey of the two specification checks in `close_clarification`
also exercised the branch just before them. A requester answered an open
question before either deadline. During the write a test omitted just
the `workflow.clarified` binding. The command, its `workflow.clarification`
receipt and specification revision 2 were present on readback. No reader,
lease or clock was patched. The normal writer binds both entries in one
transaction. The trial models a faulty producer or damaged evidence.
It does not show that a normal interrupted write can separate the two.

Under 174.38 a valid reply returns the task to enrichment on the revised
specification. When the accepted reply cannot be paired with that revision,
resume should raise `StorageConflict` and roll back. The task should stay
`waiting_human`, the question open, and the run and checkpoints unchanged.

### Observations at cf99c5c

The original experiment varied the writer in the short clarification
workflow. The committed reproducer in
`test_workflow_authority.py::test_accepted_clarification_requires_its_specification`
(moved unchanged to `test_workflow_clarification_receipts.py` under ruling
204.4) repeats the three damaged cases. The unchanged
`test_clarification_restarts_with_one_verbatim_answer_or_blocks_on_expiry`
provides the accepted and expired controls. Both selections ran with
coverage on SQLite and PostgreSQL 19. Each returned two failures and
eight passes. Both failures were the missing pointer, one per store.

| Evidence at resume | Raw result on both stores |
|---|---|
| Receipt but no revision pointer | No conflict. Task blocked on specification 1, question answered, one new task revision and one new checkpoint. |
| Pointer to a different specification at revision 2 | Conflict. Histories unchanged. |
| Pointer back to revision 1 of this specification | Conflict. Histories unchanged. |
| Valid answer and revision 2 | Enriching on revision 2. Answer preserved verbatim. |
| No accepted answer at genuine expiry | Blocked on revision 1. Question expired. |

**Delivered result.** Both missing-pointer cases had no delivery and
no outcome. The committed change of state is the defect.

### Failure and containment

`Local._suspended` and `Local._step` use the answer receipt to wake
the run and record the answer. The production RUN-12 handler for a
waiting task is the same `close_clarification` used by the short
workflow. It looks up the revision pointer alone. An absent pointer
returns a blocking advance before either specification check. The
driver accepts this legal edge. A storage error from the handler would
instead escape the stage classifier and roll the transaction back.

* Failure search used `temporalio/temporal GetUpdateOutcome completion
  missing event mutable state tests`. Temporal v1.26.2
  [resolves a known update through its completion event](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/workflow/mutable_state_impl.go#L1107-L1142).
  It distinguishes an unknown update from missing or inconsistent
  completion evidence. Its [test](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/workflow/mutable_state_impl_test.go#L1746-L1757)
  compares the committed outcome and checks an unknown id. This is a
  model for distinguishing the two reads, with no clarification or
  expiry policy.
* Containment search used `etcd-io/etcd storage mvcc missing revision
  index failed to find revision backend read transaction error range
  kvstore_txn.go`. In etcd v3.5.17 the
  [range reader](https://github.com/etcd-io/etcd/blob/v3.5.17/server/mvcc/kvstore_txn.go#L144-L178)
  allows an empty index result and rejects a missing value promised
  by an index. Its [range test](https://github.com/etcd-io/etcd/blob/v3.5.17/server/mvcc/kvstore_test.go#L180-L248)
  controls the index and backing responses separately. A fatal process
  exit would be inappropriate here. A transaction conflict can preserve
  the prior task and the command for investigation.

### Adopted under ruling 199

The stage now reads the receipt and revision pointer together before
choosing an edge. A single entry or different fingerprints raises
`StorageConflict`. The command must resolve, name this task and question,
and reproduce the receipt fingerprint. Both writer and reader use the same
canonical command hash. The existing specification checks run last.
If both entries are absent, expiry still blocks the task when due. The driver's
suspension and transaction logic is unchanged. The paired check was
adopted because it resolves contradictory evidence before publication,
while preserving both legitimate paths.

The extended short-pipeline trials used SQLite and PostgreSQL 19 with
coverage. Before the change at `207692e`, the other-task fixture first
passed a Ref to a JSON helper and stopped during serialization. Converting
the fixture reference to a mapping let both cells exercise the original
reader. Only the corrected cells count below.

| Evidence | Raw observation before | Raw observation after |
|---|---|---|
| Receipt only | Blocked on revision 1, answered | Conflict, unchanged |
| Pointer only | Suspended until expiry, then enriching on 2, expired | Suspended until expiry, then conflict, unchanged |
| Different fingerprints | Enriching on 2, answered | Conflict, unchanged |
| Another question, fingerprints matching that command | Enriching on 2, answered | Conflict, unchanged |
| Another task, fingerprints matching that command | Enriching on 2, answered | Conflict, unchanged |
| Equal fingerprints unrelated to the command | Enriching on 2, answered | Conflict, unchanged |
| Wrong specification identity or revision | Conflict | Conflict, unchanged |
| Neither entry before both deadlines | Suspended | Suspended |
| Neither entry at expiry | Blocked on 1, expired | Blocked on 1, expired |
| Complete accepted answer | Enriching on 2, answered | Enriching on 2, answered |

Each wrong advance added one revision and one checkpoint. In every
conflict the test compares the full task, run and question histories and
checkpoint ids before and after resume. After a missing-pointer conflict
the separate cancellation case ends cancelled and the run deadline case
ends failed with reason `deadline`. The unchanged
`test_clarification_restarts_with_one_verbatim_answer_or_blocks_on_expiry`
calls `assert_suspended` before either deadline with neither entry.
That helper checks acquire and resume under a valid lease for both actors.
All 22 selected cases passed after correction.

**Delivered results.** No malformed pair produced a delivery or outcome
in either version. Both subsequent endings also had no delivery or outcome.
The valid answer retained its verbatim content and the prior prompt.

## Stored release disagrees with the reviewer's command (199.7.2)

### Trigger and expected behavior

While testing the refusal at `services/task_review.py:284` under 185.7,
`test_review_matches_the_recorded_command` (then in
`test_workflow_authority.py`; moved unchanged to `test_workflow_reviews.py`
under ruling 205.3) varied one field of a stored
`ReviewDecision` at append. An eligible reviewer had decided to withhold
a synthetic escalated response. The test reads back the command, receipt,
fingerprint and decision after restoring the normal writer. In the
`decision` case the record says release while the command and its
fingerprint still say withhold. The decision digest was computed normally
for the altered value. The decision id, reviewer, step, delivery and
delivery digest did not change. No read or access check was patched.

This needs a faulty producer or inconsistent stored evidence. The normal
writer constructs the record from the accepted command in one transaction.
There is no evidence it produces this disagreement. Under 174.40 and
175.13 a review must preserve what the eligible reviewer decided.
Resume should reject the inconsistency before publication and preserve
the open question, task, run and checkpoints. No reviewed answer should
be available to the requester.

### Raw and delivered results

The short workflow ran on SQLite and PostgreSQL 19 with coverage. The
two `decision` cases failed. All ten controls passed in the same selection.

| Stored evidence | Resume and storage, each store | What the requester could read |
|---|---|---|
| Wrong step, delivery or delivery digest | Conflict and unchanged histories for each | Neither view returned an answer |
| Decision changed from withhold to release | No conflict. One new checkpoint, question answered, task partial with the target and outcome `released_by_review` | Ordinary delivery had no answer. The separate `Reviews.released` view returned the original synthetic answer exactly. |
| Unaltered withhold control | `withheld_by_review` | Neither view returned an answer |
| Unaltered release control | `released_by_review` | Only the reviewed view returned the original answer |

The last two rows use the unchanged
`test_review_requires_live_raw_access_and_exact_current_escalation`.
The defect is an erroneous release by review. The ordinary gate did
not deliver an answer. No external target was involved.

### Failure and containment

* **Failure.** `close_review` compares the step, delivery and digest and
  then takes the result from the decision alone. It does not compare
  the command or its fingerprint. The failure search for
  `temporalio/temporal GetUpdateOutcome history update completed event`
  revisited the event lookup in the earlier clarification investigation.
  Temporal v1.26.2 [loads the referenced completion and checks its type](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/workflow/mutable_state_impl.go#L1107-L1142).
  Its [test compares a committed outcome with the event and tries an unknown id](https://github.com/temporalio/temporal/blob/v1.26.2/service/history/workflow/mutable_state_impl_test.go#L1746-L1757).
  Loading and checking an independent record is useful here. A matching
  record type alone does not prove a human authorized release.
* **Containment.** `Reviews.released` checks the requester, release,
  task reference and outcome, then reads raw content under current access
  and checks the escalation. The task outcome comes from the same
  decision. It cannot independently confirm the response. A search for
  `in-toto verifylib verify link threshold products materials mismatch`
  found [agreement checks before reducing multiple records](https://github.com/in-toto/in-toto/blob/v3.0.0/in_toto/verifylib.py#L1265-L1301)
  and [unequal and equal controls](https://github.com/in-toto/in-toto/blob/v3.0.0/tests/test_verifylib.py#L1270-L1310)
  in in-toto v3.0.0. Comparing the relevant values before trusting a
  projection transfers here. Artifact thresholds and voting do not.

### Adopted under ruling 200

The stage, review view and replay now verify the same decision against
the accepted command, the receipt under the question id and the
eligibility record. The command supplies the author for the shared
fingerprint function. On entry the writer already requires this author
to be the requesting principal. Releases also require the stored material
claims to pass the writer's adverse-claim test. The requester check in
the view still comes first. The verifier runs before content access.
The writer still persists the same fields.

The following observations are from the short workflow on SQLite and
PostgreSQL 19 with coverage. Before correction at `041e0f9`, 32 of the
first 46 items failed. A focused run also captured the replay value,
a second command with another step and a historical release with a lost
receipt. These are overlapping selections. The corrected selection
passed 48/48 before and after 21 isolated mutations.

| Evidence | Original result on each store | Corrected result on each store |
|---|---|---|
| Stored release for a withhold command | Published release, replay returned release | Both conflict |
| Stored withhold for release | Published withhold | Conflict |
| Wrong reason, alternate command, command for a different step or task | Published withhold | Conflict |
| Changed command delivery or digest | Published withhold | Conflict |
| Changed decision step, delivery or digest | Conflict | Conflict |
| Changed decision author, or both authors different from the eligible principal | Published withhold | Conflict |
| Receipt hash differs, or command absent | Published withhold | Conflict |
| Matching release records despite an adverse material claim | Published release | Conflict |
| Replaced decision policy reference alone | Published the same release | Same result and view, no change to policy resolution |
| Previously released task with a contradictory decision or a missing or redirected receipt | Read and returned content | Conflict before the content reader |
| Decision and command without an index entry | Suspended until expiry, then review expired | Same |
| Valid release and withhold | Each committed and replayed the chosen decision | Same |

For the adverse case the genuine release request was first denied by
the writer. Only the test producer stored the contradictory records.
The historical fixture supplies an already published task to isolate
the reader. With the verifier enabled every refused closure preserved
task, run and question histories and the checkpoint list. The two
independent subsequent endings, cancellation and run deadline, both
ended the task without a delivery or outcome.

**Delivered results.** The ordinary view returned no answer throughout.
Before correction the contradictory and adverse releases and the
historical cases revealed the synthetic response through the review
view. After correction none revealed it, including after either ending.
A genuine release still returned the original response. Withhold and
expiry revealed nothing.

**Limit.** A decision and command stored without the receipt cannot be
found through the question's index. The step remains suspended until
expiry and the answer stays withheld. The historical read with a lost
receipt tests a separate condition where the task already names a
release. No change to expiry behavior was made.

## Ballot receipt names a revision that was never the result (200.6, 201.3; 199.5 correction 1)

### Trigger and expected behavior

Found in the 200.6 survey of `after_ballot` and `wake` against the
approval service. After Lee and Robin approve the `action-approved`
ballot, a wake stores the `workflow.approval` receipt under the question
id. In the trial the stored receipt names the pending revision 1 of the
request (reference and digest of revision 1, or one of the two) while
the request is approved at revision 2. The approval service's current
request is unchanged. This needs a faulty producer or a damaged index
row; the ordinary writer binds the reference and digest of the result it
has just read in the same transaction, and no evidence shows it storing
another revision.

Expected: the stage follows the approval service's current request, as
designed, and the receipt is the record of what the wake saw, so a
receipt naming a revision that was never the result is refused with
`StorageConflict` by `wake` and by the stage's `after_ballot`, with the
task view unchanged. A receipt naming an earlier approved revision after
the request was later consumed, expired or revoked is the ordinary
history and must still be accepted.

### Raw and delivered results before the check

| Run | Raw result | Delivered |
|---|---|---|
| Retained trial at the commit before (the 200.6 red record kept outside the repository with the 3b-2c-1 evidence, SQLite and PostgreSQL 19, "2 failed in 49.83s") | `wake` returned `True` for the damaged receipt; the next advance moved the task to `executing` on the request approved at revision 2; one question answered; no execution; one model call | Nothing: outcome `None`, no delivery |
| Fresh at `35e7390` with the committed damage test (SQLite and PostgreSQL 19, 18 December 2026) | `DID NOT RAISE StorageConflict` at `planning_checks.py:172` (the damaged receipt was accepted by `wake`) on both stores | Not reached |

The outcome was correct and the stored receipt was wrong without
anything noticing. The value of the check is reconstruction: a history
whose receipt names a revision that was never the result cannot be
rebuilt from its references.

### Failure and containment

* **Failure.** `wake` binds the receipt only when none exists and never
  reads it again; `after_ballot` decides from the approval service
  alone. Nothing compares the stored receipt with the request history.
* **Containment.** The signal writer's position test (`waiting`,
  principal, request head) and `after_ballot`'s binding test compare the
  question and the request, not the receipt.
* **Searches.** No new search. The stored-record comparisons recorded in
  *Stored release disagrees with the reviewer's command (199.7.2)* cover
  this failure: Temporal v1.26.2 loads the referenced completion and
  checks it against the event before using it (point of failure), and
  in-toto v3.0.0 compares the relevant values of independent records
  before trusting a projection (point of containment). The same limits
  apply: a matching record proves consistency, not that a human
  authorised the result.

### Adopted under rulings 201 and 203

`_check_ballot_receipt` (`services/task_actions.py`, +36/−1 at
`3a53d2b`) runs inside the read transaction of `wake` and `after_ballot`.
With no receipt it does nothing. When the current request was revoked,
expired or consumed and the receipt names another revision, the named
revision must exist (otherwise `Missing approval receipt evidence.`),
belong to the same request, precede the head and be `approved`
(otherwise `Invalid historical approval receipt.`). In every case the
receipt's reference and fingerprint must equal those of the revision it
names (otherwise `Inconsistent approval receipt.`). It is a read-side
comparison raising `StorageConflict` in a module this pull request
changes; nothing a valid path stores or returns changes.

**Damaged receipts (the original failure), at the candidate.** The three
damages of `test_action_ballot_belongs_to_current_request` (`pending`,
`reference`, `fingerprint`) each raise the conflict from `wake` and from
`advance`, and the task view is unchanged after each. The undamaged
advance then moves the task to `executing` with no outcome, no delivery
and no external effect. Both stores pass. The function-level
`test_only_an_actual_approval_can_precede_a_revocation` refuses a
receipt naming the pending, a foreign, a later or an absent revision and
accepts the approved revision before and after its revocation.

**Ordinary histories (the positive controls, 201.4.1 and 203.5.1).**
`test_recorded_ballot_follows_ordinary_histories` drives each history
through the real services and asserts the whole trail. It was run in
`test_workflow_ballots.py` and moved unchanged to
`test_workflow_ballot_histories.py` (part `workflow-receipts`) under
ruling 204.4; the 14 item ids are the same apart from the module path. The same file
ran once at `35e7390` (scratch worktree, product code of that commit)
and once at the candidate, on SQLite, PostgreSQL 14.25 and
PostgreSQL 19.0: 7 passed in each of the six runs, and the recorded
trails are byte-identical across all six. "Resume" is one `acquire` and
`advance` of the ballot stage after the second wake; it is `running`
with problem code `null` everywhere.

| History | Second `wake`, 35e7390 | Second `wake`, candidate | Resume, 35e7390 | Resume, candidate | Task / request / executions / human step, both commits |
|---|---|---|---|---|---|
| (a) consumed by the execution | `StorageConflict` "The pending ballot changed." | same | not suspended | not suspended | `validating` / `consumed` r3 / 1 / `answered` |
| (b) expired | `True` | `True` | not suspended | not suspended | `enriching` / `expired` r3 / 0 / `answered` |
| (c) revoked by a rejection after quorum | `True` | `True` | suspended | suspended | `blocked` / `revoked` r3 / 0 / `answered` |
| (d) revoked by withdrawing an approving ballot | `True` | `True` | suspended | suspended | `blocked` / `revoked` r3 / 0 / `answered` |
| (e) a further ballot that changes nothing | `True` | `True` | not suspended | not suspended | `executing` / `approved` r2 / 0 / `answered` |
| (f) the wake records a rejection | `True` | `True` | suspended | suspended | `blocked` / `rejected` r2 / 0 / `answered` |
| (a) then the public `ResumeTask` after consumption | no wake issued (`waiting` is `None`) | same | `tasks.run` returned the operation `completed`, no conflict | same | `completed` (outcome `released`) / `consumed` r3 / 1 / `answered` |

The historical branch is taken in (a) to (d) and accepts each time. In
(a) the conflict comes from the signal writer's position test, not from
the receipt check, and it is the same at `35e7390`; ruling 203.3 records
why the late direct `wake` is correctly refused and why the public path,
shown in the last row, does not issue it.

Raw and delivered results are the same in every ordinary history at both
commits: no outcome until the public resume completes the task with one
execution, and no delivery in (a) to (f). The check is kept (201.4.1 as
amended by 203.3.2). Mutation rows: *Ballot receipt evidence (201.4.2
and 203.2.3)* in `wp-13-action-mutations.md`.

### Limit

A receipt that is consistent with a genuine earlier approved revision of
the same request is accepted even if a producer substituted it on
purpose; the check proves that the receipt names a revision that was an
approval, not which wake wrote it. Histories with more than one replan
and a wake by a principal other than the requester were not exercised.

## Kit item at 46.5 seconds on PostgreSQL 14 (205.5)

Recorded under ruling 205.5 from retained output only. No diagnostic run
was made.

### Trigger, expected and observed

- **Trigger.** The repeat whole-group run of `workflow-kit` at `af3d107`
  under ruling 204.6.2, on PostgreSQL 14.25.0 started for the run (port
  48639). The command was `-n 2 --dist=worksteal` with coverage and the
  ci.yml kit selection. It ran from 01:24:17 to 01:36:07 UTC on
  2026-12-19.
- **Expected.** Every kit item at or below 30 seconds.
- **Observed.**
  `test_workflow_authority.py::test_review_matches_the_recorded_command[asyncio-postgres-author]`
  passed in 46.499 seconds. In the other five whole-group kit runs since
  the function was added, the same item took 19.503 seconds (pass 1,
  PostgreSQL 14), 16.560 (pass 1, PostgreSQL 19), 16.203 (pass 2,
  PostgreSQL 19), 21.393 (r204, PostgreSQL 14) and 17.964 (r204,
  PostgreSQL 19). The next-slowest item in the same run took 24.957
  seconds. All 130 items passed in 704.01 seconds, and the serial sum was
  1,381.994 seconds, against 1,417.603 seconds in the first r204 run on
  PostgreSQL 14.

### Retained data

- **JUnit.** The file records only the total of 46.499 seconds. It has no
  setup, call or teardown split, and the test case has an empty properties
  element.
- **Durations report** (`--durations=25`). The call phase took 42.61
  seconds, so setup and teardown together took 3.889 seconds. Neither
  phase is in the 25 slowest, so they are not retained separately.
- **Load averages** (1, 5 and 15 minutes). They were 1.32, 1.86 and 1.96
  at the start and 1.99, 2.23 and 2.11 at the end. No other pytest process
  was running at the start.
- **Log.** Apart from the progress dots, coverage and the durations table,
  the log has nothing for the item: no warning, no suspended-frame report
  and no watchdog dump. The suspended-frame report fires at 48 seconds and
  the watchdog at 60.
- **Server log.** The PostgreSQL server log was deleted with the server's
  data directory when the run ended.

The retained data does not resolve the extra time of about 25 seconds in
the call phase into individual waits. It cannot show whether it was a
single wait of more than 15 seconds.

### Disposition

Ruling 205.2 attributes the kit ceiling breaches to placement. The 44
review-command items move to `workflow-reviews` (205.3), with a 75-second
item ceiling. The cause of this one excess is not diagnosed.

## Remaining readers of 200.6 (3b-2c-2)

Ruling 200.6 asks for each reader that turns a stored answer or receipt
into a state, an outcome or a view to be checked against its command.
`after_ballot` and `wake` were closed under 201 and 203. This section
covers the other four at `984fb12`. No reader needed a correction under
199.5 or 200.5; the work is test-only.

Each new case alters one stored value through the repository or index
API and asserts the exact refusal. Each was then checked by a
single-condition trial: the condition was replaced by `False` in a
copied source tree and the SQLite items were run, with unchanged
controls before and after (16 items each, all passed). The raw output
is kept in the evidence archive under `survey/trials/reader-*`.

| Reader | Condition | Result | Detected by |
|---|---|---|---|
| `task_intake._current` (`workflow.create`) | `run.principal != ctx.principal` (153.1) | test added | `test_create_replay_requires_its_binding[principal]` |
| | `run.task.id != intake.task.id` (153.2) | test added | `…[task]` |
| | `operation.id != intake.operation.id` (153.3) | test added | `…[operation]` |
| | `operation.run != intake.run` (153.4) | test added | `…[run]` |
| | `run.pipeline_digest != self.pipeline_digest` (153.5) | test added | `…[pipeline]` |
| | `command.request != intake.request` (156.1) | test added | `…[request]` |
| stage index `_result` (`workflow.stage`) | entry absent (179.1) | test added | `test_stage_reader_requires_its_evidence[*]` |
| | digest against fingerprint (187.1) | test added | same, all eight stages |
| | run anchor (187.2) | existing | same |
| | stage name (187.3) | test added | same |
| | iteration (187.4) | test added | same |
| | minimum outputs (192.1) | existing | same |
| task index in `Tasks.read` (`workflow.task`) | reference kind (656.1) | test added | `test_task_index_requires_its_run` |
| | tenant (656.2) | test added | same |
| | entry absent (660.1) | existing | `test_workflow_s1.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[cancelled]` |
| | other principal (665.1) | existing | same |
| | run of another task (665.2) | test added | `test_task_index_requires_its_run` |
| | mode history names another task (673.1) | test added | same |
| | mode history repeats itself (673.2) | test added | same; with the check removed the read loops until the 240-second watchdog |
| review and clarification views | see below | closed by existing checks | `test_review_matches_the_recorded_command[*]`, `test_accepted_clarification_requires_its_specification[*]`, the ballot and ballot-history tests |

The positive control of each new test is the unaltered read: the
replayed create finishes once and replays to the same operation, the
stage reader returns the indexed checkpoint, and the task view returns
the created operation with its mode history. All three tests also
passed on PostgreSQL 14 and 19 (16 items on each).

`Tasks.read` exposes only the run's `waiting` reference and the gaps of
a current gate. The content views behind it are `Reviews.read`,
`Reviews.released`, `close_review`, `Clarifications.answer` and
`close_clarification`. Their index readers are the 199.3 and 200.3
resolvers and the ballot receipt check, which the tests above hold.
The remaining comparisons in these paths that no test reached are
step and run-row comparisons. They are classified with the 185.7
survey below.

Limits, not corrected:

- The stage index reader compares the indexed checkpoint with the run
  anchor, stage, iteration and digest. A fabricated checkpoint that is
  consistent in all four, written together with its index entry, is
  accepted. Detecting it would need a comparison with the committed
  checkpoint chain, which the storage port does not offer. Ruling 208.6
  records it as an open limit (see *Fabricated checkpoint with its index
  entry (208.6)*).
- `Tasks.read` took the operation from the run row and did not check
  that the operation names the same task and run. This reads a primary
  record rather than an index, which is outside 200.6 as written. It was
  brought to the Architect and corrected under ruling 208.5 (see *The
  task view and its operation (208.5)*).

## Refusal survey of 185.7 (3b-2c-2)

Ruling 185.7 asks for every refusal condition in `services/task_review.py`,
`task_clarification.py`, `task_intake.py`, `task_runtime.py`,
`services/workflow.py` and `adapters/workflow/local.py` to be replaced so
that it never refuses. The SQLite cells of the tests that exercise the
module are then run, and the result is recorded. No refusal that is the
only barrier may remain undetected. Source is unchanged from `984fb12`;
this work is test-only.

### Method

1. A script listed every `raise` in the six modules (318 sites). It
   numbered the operands of a top-level `or` in the guarding `if` as
   disjuncts (305 conditions). A raise with no guarding `if` (an except
   handler, an `else` branch or a function body) became one site of
   kind "other" (13). Each key is `<module>-<raise line>.<disjunct>`,
   with line numbers at `984fb12`.
2. A traced run recorded, for each condition, the SQLite items in which
   it evaluated true. The selection was `tests/contract/test_workflow_engine.py`
   and `tests/integration/test_workflow_*.py`. The first trace, on
   committed tests only, left 227 conditions and raises never reached.
   Tests were added for them, and the trace was repeated with the new
   tests: 287 passed, 280 PostgreSQL cells skipped, in 1,140 s. 298 of
   the 305 conditions were then witnessed in 241 items.
3. For each witnessed condition, a trial copied `src/eaief` and replaced
   that one expression with `False` (checked by AST equality). It then
   ran the condition's witness items. A trial counts as detected when
   at least one item fails. 294 of 298 were detected. The four survivors
   are `task_review-301.3`, which needed a sole-condition case (added
   and detected), and the three defence-in-depth rows below.
4. Unchanged controls ran before the trials (the 241 witness items, all
   passed) and after them, over the whole SQLite selection with the new
   tests (280 items, all passed in 1,123 s).

**Delivered results.** The deliverable is the classification table
posted on PR #86. **Raw results.** The raw trial outputs are kept in
the evidence archive, separately: under `survey/final/<key>` for the
witness trials and controls, and `survey/trials/*` for the targeted
and combined trials. Each holds the change applied, the selected
items, the run log, the JUnit file and the result.

### Result

| Module | Conditions | detected by | test added | defence in depth | other: manual | other: propagates |
|---|---:|---:|---:|---:|---:|---:|
| local | 89 | 22 | 58 | 4 | 1 | 4 |
| task_clarification | 45 | 10 | 34 | 0 | 1 | 0 |
| task_intake | 25 | 10 | 13 | 0 | 1 | 1 |
| task_review | 66 | 26 | 36 | 3 | 1 | 0 |
| task_runtime | 79 | 19 | 52 | 4 | 4 | 0 |
| workflow | 14 | 2 | 11 | 1 | 0 | 0 |
| **total** | 318 | 89 | 204 | 12 | 8 | 5 |

The table is at `984fb12` with the 208.5 correction applied: before it,
`task_runtime-705.1` and `750.1` were "test added" (206 and 10 in the
total row). The check of 208.5 in `Tasks.read` now refuses their input
first, so they moved to defence in depth.

### Reconciliation with the posted table (210.6.5)

The table posted on PR #86 (comment 7864682668) gives local 23 detected
and 57 test added, and totals of 90 detected, 205 test added and 10
defence in depth. This record gives local 22 and 58, and totals of 89,
206 and 10 before the 208.5 move (89, 204 and 12 after it). The two
differ in one row, `local-689.1`. Its trial failed one of two witness
items, `test_local_disposition_refusals[718.2-reconciling-restart]`, a
case added in this checkpoint for `local-718.2`. The posted table was
generated from the trial results and counts any failing witness as
"detected by". This record applies the definition below, under which
only a test present at `99ef58c` counts, so the row is "test added".
Every other row is classified identically. The posted table is
therefore off by this one row; the record stands. Read against the
posted table, its totals after 208.5 would be 90, 203 and 12.

"Detected by" names a test present at `99ef58c` that failed in the
trial. "Test added" names a test added in this checkpoint. That test
makes the condition true, asserts the exact exception and message, and
has an unaltered positive control. Its single-condition trial fails.
No condition is undetected and no defect was found, so no correction
under 199.5 or 200.5 was used.

### Defence in depth

In each row below, the target alone was replaced and the test still
passed. The other check was then replaced as well, and the test failed.

| Condition | Refused by | Trials |
|---|---|---|
| `local-274.1`, `local-274.2` (settles stage without a prepared predecessor) | `local-153.3` at configuration: the stage before a settles stage must be named and prepared; the pipeline is fixed at bind | `lo-274.x`, `lo-274.x+153.3` |
| `local-373.1` (signal without a timer) | `local-366.3` "The signal does not address an open step." | `lo-373.1`, `lo-373.1+366.3` |
| `local-718.2` (replan while reconciling) | `local-689.1` "A replan requires a configured earlier stage." | `lo-718.2`, `lo-718.2+689.1` |
| `task_review-48.1` (escalation delivery of another task) | `task_review-45.1` "This delivery has been superseded." | `rv-task_review-48.1`, combined |
| `task_review-166.1`, `166.2` (decide by another task or the requester) | `task_review-132.2` and `132.1` in `_authorize`, evaluated by prepare on the same run, task and reviewer | `rv-task_review-166.x`, combined |
| `task_runtime-523.1` (recorded plan without output) | `task_runtime-523.2` in the same `if`: `None != text` | `rt-523.1`, `rt-523.1+523.2` |
| `task_runtime-772.1` (operation reference of another kind) | `records.py:157` `RevisionRepository.get` "Revision unavailable.", re-raised by `task_runtime-778` as "Operation unavailable." | `rt-772.1`, `rt-772.1+records-157.2` |
| `workflow-66.1` (coordinator without a caller) | `workflow-66.4` (binding of the stamp), same message | `ia-workflow-66.1`, combined |
| `task_runtime-705.1`, `750.1` (`run` and `cancel` on an operation without a run) | the 208.5 run comparison in `Tasks.read`, "The task operation belongs to another run.", which both commands call first | `d208-705`, `d208-750`, `d208-705+run`, `d208-750+run` |

For `task_runtime-772.1` the other check runs later in the same read,
not before. It refuses the same input before any record is returned.

### Raises without a condition

| Site | Class | Evidence |
|---|---|---|
| `local-286` | manual | `test_local_disposition_refusals[286-missing-checkpoint]`: "Missing previous stage." with the `MissingRecord` cause |
| `task_clarification-214` | manual | `test_closing_requires_the_suspended_clarification` |
| `task_intake-320` | manual | `test_intake_finish_requires_its_binding_and_a_pending_current_run`: "A model-assisted task needs a budget." recorded as the outcome |
| `task_review-67` | manual | `test_review_requires_its_stored_evidence_and_escalation`: "Missing review evidence." on replay and on resume |
| `task_runtime-165`, `315`, `635`, `778` | manual | `test_runtime_entry_points_refuse_foreign_or_unbound_targets`, `test_analysis_stage_driver_refuses_inconsistent_inputs` |
| `local-517`, `564`, `568`, `630`, `task_intake-322` | propagates | Each re-raises an earlier error unchanged: the cancellation, or a `StorageError` from prepare or apply |

### Limits

- Some conditions can only be reached through a collaborator replaced
  in the test: `supports_workflow`, the gate reader for
  `task_runtime-635`, and the coordinator enforcement for `workflow-66.x`.
  Others are reached by direct calls to private steps (`_open`,
  `close_review`, `close_clarification`, `Tasks._drive`, a stage's
  `apply`). In both cases the test proves that the check refuses, not
  that a production path reaches it.
- `task_review-123.1` and `123.2` are detected only because the test
  asserts that no policy evaluation happens before the refusal.
- With `task_runtime-673.2` removed, the mode-history read loops. The
  240-second faulthandler watchdog ends the run without a JUnit file,
  so the detection is taken from the run log.
- The trials ran on SQLite only, as 185.7 asks. The new tests run on
  both stores in the gate.

## Reconstruction audit over reference and interruption runs (195.7)

174.47 and 174.48 require the oracle in `tests/oracles/workflow_history.py`
to rebuild every reference task and every interrupted run from the store
alone. The audit checks this against what the tests actually run, not
against a reading of the code.

### Method

A pytest plugin, kept with the raw evidence and not part of the
repository, wrapped two sets of calls:

- the engine's `start`, `resume` and `cancel` and the service's `run`,
  `resume` and `cancel`, recording each run and the status the engine
  reported;
- the four reconstruction checks: `completed_history`,
  `suspended_history`, `_receipts` and the S1 `trace_delivery`.

It recorded, for each test item, which run each oracle call covered.
No assertion was changed. The SQLite cells of
`tests/contract/test_workflow_engine.py` and
`tests/integration/test_workflow_*.py` ran with the plugin: 280 passed
in 1,145 s. A run whose operations happen only in a killed worker
subprocess shows no engine status, so its row is taken from the oracle
call made after resume.

### Findings and changes

The audit found five gaps. Each was closed by a test-only change that
adds an oracle call; no assertion was weakened.

| Test | Before | Change |
|---|---|---|
| `test_workflow_recovery.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[supported, unsupported, rebuild]` | Completed runs with no rebuild. `supported` is the README quick start. | `completed_history` on the analysis route, compared with the operation, task and modes the engine returned. `supported` and `rebuild` also get the AC-17 trace of every present claim. |
| same, `[unassessed]`, `[still-invalid]` | Blocked runs with no rebuild | `suspended_history` on `ANALYSIS[:7]` and `ANALYSIS[:9]` |
| same, `[close]` | Recovered prefix after a closed engine not rebuilt | `suspended_history` on `ANALYSIS[:3]` after recovery |
| `test_workflow_recovery.py::test_resume_after_downtime_preserves_step_and_requester` | Completed after a timer fired during downtime, no rebuild | `completed_history` on the kit route, compared with the engine's query and the stored task |
| `test_workflow_reversals.py::test_compensation_after_last_replan` and `test_settled_mismatch_at_limit[zero]` | Blocked after compensation, checked by `check_commit` only (RUN-17, edges, audits) | `suspended_history` on the route derived from `action_stages`, including the replanned round and its expired and answered ballots |

Each expected route is derived from `ANALYSIS` or `action_stages`. The
blocked prefixes were read once from the store and checked against the
stage at which each case is built to stop: assessment for `unassessed`,
context for `still-invalid`, scoping for `close`. All the changed items
pass on SQLite. The longest is `test_settled_mismatch_at_limit[deadline]`,
which is unchanged, at 46 s single-process. The gate runs them on
PostgreSQL 14 and 19.

### Coverage after the change

| Ending | Runs | Rebuilt by |
|---|---|---|
| Completed: S1 (041 ×4, plus `supported`, `unsupported` and `rebuild`), S2 (×4), the S2 clarification, S4 (`action-approved`, `action-unconditional`), the five kill segments and their control, the round interruption and its baseline, the submission kill, the reversal with a new ballot, downtime and the three fresh-process kit cases | 28 | `completed_history` (the kit cases on the kit route). Receipts are resolved for every S4 run. Every present S1 claim is traced through AC-17, in the 041 cases and in `supported` and `rebuild`. |
| Suspended or blocked: S4 expiry and risk, S2 missing, the S1 recovery cases `unassessed`, `still-invalid` and `close`, the two blocked reversals | 8 | `suspended_history` |
| Cancelled or failed: four cancellations, two deadline cases in `test_workflow_processes.py`, `test_settled_mismatch_at_limit[deadline]` | 7 | The embedded `cancelled` case is rebuilt by `cancelled_history` (210.6.2). The other six are not rebuilt; what each checks is in *Cancelled and failed endings under m27 (210.6.2, L-3)*, which corrects the earlier claim that each checks its own edges and events. |
| Still running after a refused step: `test_replanned_dispatch_belongs_to_the_current_action[*]`, `test_settled_round_resumes_without_a_second_call_or_charge`, the refusal cases of `test_action_refusal_at_publication` | — | Not rebuilt. Each compares a store snapshot before and after the refused step. The enrichment round test builds its task directly, with no intake route to rebuild. |

The completed digests are compared with an answer key in the 041 cases
(`check_041`) and in the interruption suites (`unconditional_digest`).
The audit chain is verified by `_check_audits` in every rebuild.

### Limits

- No oracle rebuilds a cancelled or failed history. Adding one would
  extend the 174.47 oracle beyond completed and suspended paths, so it
  is brought to the Architect, not added here.
- The public conformance kit (`test_public_workflow_kit`) cannot import
  the oracle, by design. The kit route is rebuilt by the process and
  downtime tests instead.

## The task view and its operation (208.5)

### Trigger, expected and observed

* **Trigger.** The current run row of a task names an operation that
  belongs to another task or run of the same tenant. Three variants were
  tested:
  - (a) the operation of another task of the same principal;
  - (b) the operation of another principal's task;
  - (c) an operation without a run.

  A fourth variant names this task's run but another task. The intake
  writes the operation and the run together, each naming the other, so
  every variant needs a faulty producer or a damaged row.
* **Expected.** A typed `StorageConflict`. Nothing is returned and nothing
  is acted on.
* **Observed at `7e2c11d`** (the tree of `88d198c`, before the change), on
  SQLite and on PostgreSQL 19, for each call on the task.
  - Variants (a) and (b):
    - `Tasks.read` returned the other operation.
    - `run` and `resume` were directed at the other task's run. The
      test stops each command at the engine's `acquire`, so no stage ran.
    - `cancel` cancelled the other task's run. Its operation, task and
      run row each got a new revision.
    - In (b) this is another principal's run. It was posted as its own
      comment under 208.5.7.
  - Variant (c): `Tasks.read` returned the operation, and the commands
    were refused with "The task has no workflow."
  - Fourth variant: `Tasks.read` returned the operation, and `run` and
    `resume` went to the task's own run. `cancel` was refused in the
    engine with "Inconsistent workflow position."

### Failure and containment

The recorded searches cover this failure, and I reused them; no new
search was made.
* **Failure.** Temporal v1.26.2 (see *Stored release disagrees with the
  reviewer's command*) loads the record that a pointer names and
  compares it with the record that authorises it, before use. Here,
  `Tasks.read` takes the operation from the run row. The authorising
  records are the task being read and the run anchor in the task
  index. The operation is compared with both.
* **Containment.** in-toto v3.0.0 compares the relevant values of each
  record before a projection is trusted (same section). Here, the view
  is the projection: `run` and `cancel` act on `view.operation.run`.
  Refusing in the read therefore keeps every caller from acting on
  another run.
* **Limits of the technique.** Neither project addresses a record that
  agrees with its authorising records but was written without
  authority. That case is the open limit of 208.6.

### Adopted under ruling 208.5

`Tasks.read` (`src/eaief/services/task_runtime.py`) loads the operation.
In the same read, it now requires:
- `operation.task` names the task being read (same kind, id and tenant;
  the operation carries the task's latest revision);
- `operation.run` equals the run anchor given by the task index.

Otherwise it raises `StorageConflict("The task operation belongs to
another run.")`, before anything is returned.

`run`, `resume` and `cancel` still take their run from
`view.operation.run`. After the check, that run equals the checked
anchor. Taking the anchor itself would have meant adding a field to the
public `TaskView`, which widens the change, so they were left as they
are.

Nothing else changed: no error type, reason, event, state, contract,
driver or storage port.

### Raw results and delivered results

`test_task_view_requires_the_operation_of_its_run`
(`tests/integration/test_workflow_indexes.py`, kit) runs on both stores.
- **Raw.** For each call (`read`, `run`, `resume`, `cancel`), the test
  prints one record: what was returned or raised, which run reached the
  engine (`acquire`, `cancel`, `reopen`), and which run, task and
  operation rows got a new revision. Red record: 8 failed, 2 passed (the
  controls). Green record: 10 passed. Both records are kept with the
  evidence (`r208/red`, `r208/green`).
- **Delivered.** After the change, every tampered variant yields the
  same refusal from each call: nothing reaches the engine, and no row
  changes. The other task's operation keeps its revision.
- **Positive control.** An ordinary task is read and returns its own
  operation. `run` and `resume` reach its own run, and `cancel` cancels
  it.

The 185.7 survey test `test_runtime_entry_points_refuse_foreign_or_unbound_targets`
now expects this refusal for an operation without a run. As a result,
`task_runtime-705.1` and `750.1` are defence in depth (see the survey
section).

Mutation trials, on SQLite and PostgreSQL 19. Controls passed 6 of 6
items on each store before the first trial and after the last.

| Change | Detected by (both stores) |
|---|---|
| Task comparison replaced by `False` | `[foreign-task]`: `read` returns the operation |
| Run comparison replaced by `False` | `[no-run]`, and the survey test ("The task has no workflow." instead of the new refusal) |
| 705.1 alone, or 750.1 alone | not detected; the read refuses first |
| 705.1 with the run comparison | `[no-run]`: `run` reaches the engine with no run; survey test: DID NOT RAISE |
| 750.1 with the run comparison | `[no-run]`: `cancel` reaches the engine with no run |

The selected items, change, logs and JUnit files are kept per trial under
`matrix/runs/<name>`.

### Limit

The engine stop in the test is a replaced `acquire`. For `run` and
`resume`, the red record therefore shows which run the command was
directed at, not what driving that run would have done.

## Fabricated checkpoint with its index entry (208.6)

* **Trigger.** A writer with direct access to the store writes a
  `StageCheckpoint` together with its `workflow.stage` index entry. The
  two agree in the run anchor, stage, iteration and digest, but the
  checkpoint was not committed by the stage.
* **What the stage reader compares.** `_result` in `task_runtime.py`
  requires all of the following, or refuses with `StorageConflict`:
  - an index entry under the digest of run, stage and iteration;
  - the checkpoint's digest equal to the entry's fingerprint;
  - the checkpoint's run, stage and iteration equal to the requested
    ones;
  - at least the minimum number of outputs for the stage.
* **What it cannot compare.** Whether the stage itself committed the
  pair. A checkpoint that agrees with its index entry is, for the reader,
  the written one. Telling them apart needs a commitment kept outside
  those rows, such as a chained or signed record of what the writer
  committed. That is a storage-port capability, not part of WP-13.
* **What later steps compare** (by reading, not by a run):
  - RUN-11 to RUN-21 compare the sufficiency report named by the RUN-08
    checkpoint with the report of the current published gate.
  - A prerequisite's last output is opened through its own reader:
    `context.reopen` for a context package, and the delivery gate
    reader and delivery data for a delivery.
  - The action path compares the proposal and dispatch checkpoints with
    the proposed action, the ballot receipt and the dispatch status.

  So a fabricated checkpoint can redirect a stage only to records that
  pass their own readers for the same task.
* **Open limit beside it (210.5.3).** A direct evaluation of the
  sufficiency check over a fabricated specification revision returns
  what the stored revision supports (`not_applicable` in B6 of 209.4.3),
  because the check evaluates what is stored. The workflow refuses to
  advance on that revision since 209.4.3; the direct evaluation is not
  changed. Recorded here, no product change.
* **Open limit beside it (211.3).** From the store alone a notice is
  tied to its records by subject and evidence, not to a stage attempt.
  A checkpoint links what the engine's own fenced transaction publishes
  (the task edges and `Advance.events`). A service notice commits in the
  service's transaction before the checkpoint, and a replayed call
  writes no second notice, so linking it would need the outbox read by
  request, which no port offers. It goes on the next-contract-version
  card with the "a stage ended" event of 175.10.4.
* **Disposition.** No product change, and no test that would claim to
  detect it (ruling 208.6). It is listed with the open limits in the PR
  body. Whether the storage port should carry a committed chain goes to
  the final WP-13 ruling as a candidate.

## The workflow-runtime part (208.4)

Ruling 208.4 moves five 185.7 survey functions, with their helpers and
unchanged, from `test_workflow_s1.py` to `test_workflow_runtime.py`:
- `test_runtime_refuses_an_incoherent_installation`;
- `test_runtime_entry_points_refuse_foreign_or_unbound_targets`;
- `test_analysis_stage_driver_refuses_inconsistent_inputs`;
- `test_action_stage_driver_requires_a_final_recorded_model_answer`;
- `test_delegated_planning_requires_an_agent`.

They run as the `workflow-runtime` part in both families.
`test_workflow_s1.py` keeps the four embedded S1 cases and stays in
`workflow-limits`.

The analysis driver item was the longest in `workflow-limits`: 72.9 s
on SQLite in the PostgreSQL 14 job, against the 75 s ceiling. It is now
split into one case per stage. Each case drives a fresh run to its
stage, asserts its refusals and ends with its own control:

| Case | Refusals | Control |
|---|---|---|
| `run-03-publication` | 447.1, 447.2, 479.1, 372.2 | the configured installation publishes RUN-03 (`scoped`) before and after the refusals |
| `run-11-gate` | 419.1, 419.2, 419.3, 576.1 | RUN-11 drives before the changes and again after the published gate is restored |
| `run-13-model` | 604.1, 604.2 | the configured model's answer advances the same run to RUN-18 |
| `run-14-predecessor` | 635 (no condition; the message is asserted) | the same cursor drives under its own name, RUN-18 |
| `run-21-delivery` | 452.1 | the same run completes and its delivery is released |

**Fault trials** (`trial.py`, a copied `src/eaief` at the split, the five
SQLite cases):
- the control trial passed 5 of 5;
- each of the 11 conditions, replaced by `False`, failed exactly the
  case named for it in the table and no other case.

**Collection.** 4,366 items before the move and 4,366 after it, with
the same ids apart from the module. After the split there are 4,374:
the two analysis driver items become ten.

## Accepted answer and the specification it produced (209.4.3, L-1; 199.5 correction 2)

### Trigger, expected and observed

* **Trigger.** Reported by the Reviewer at `bea87aa` (finding L-1). An
  accepted clarification whose evidence is consistent in itself but does
  not belong together. Each variant needs a faulty producer:
  - B2: both receipts name a stored command for the same question and
    task with another answer, and carry its fingerprint;
  - B5: the same, with a command written by another principal;
  - B6: specification revision 2 is stored with a value the requester
    did not give (`inspector` = `vacant`), with genuine receipts;
  - a fourth variant (added here): revision 2 is stored under another
    author, with genuine receipts and content.
* **Expected.** `StorageConflict` at the resume; the task does not move,
  the question stays open, no checkpoint is added.
* **Observed at `a22bfbf`** on SQLite, PostgreSQL 14 and PostgreSQL 19,
  with identical results: the resume returned `running` with no problem.
  The task advanced from `waiting_human` to `enriching` on revision 2,
  the question became `answered` and one checkpoint was added. There was
  no outcome and no delivery. `close_clarification` compared only the
  identity and revision of the stored specification.
* **What the sufficiency check then did (B6).** Evaluated after the
  resume, the gate read the substituted revision. The conditional
  requirement (`inspector` not `vacant`) became inapplicable and the
  decision was `not_applicable`. With the requester's own answer, the
  same evaluation returned `blocked`. `not_applicable` is one of the
  decisions that let the stage driver and context selection continue,
  so the substituted value would have taken the task past its gate.

### Failure and containment

The recorded searches cover this failure, and I reused them; no new
search was made.
* **Failure.** Temporal v1.26.2 (see *Accepted clarification with no
  revision pointer* and *Stored release disagrees with the reviewer's
  command*) loads the record a completion names and checks it before
  use. Here the pointer names a specification, and the record that
  authorises it is the accepted command. The check now rebuilds what
  the command produces from the previous revision and compares it.
* **Containment.** in-toto v3.0.0 compares the relevant values of
  independent records before a projection is trusted. Here the
  projection is the task's specification pointer: the content, the
  command's author and the specification's author are compared with the
  previous revision and the run's principal before the edge is taken.
* **Limits of the technique.** A specification that the command did
  produce but that was written without authority is not detected; that
  is the open limit of 208.6.

### Adopted under ruling 209.4.3

`close_clarification` (`src/eaief/services/task_clarification.py`),
after its existing checks and in the step's own transaction, reads the
previous specification named by the task and the asked field from the
question's report. It rebuilds the content the command produces (the
previous content, the asked field set to the answer and its ambiguity
removed, as `Clarifications.answer` builds it) and requires:
- the stored revision's content digest equals the rebuilt one;
- the command's author is the run's principal;
- the stored revision's author is the run's principal.

Otherwise it raises `StorageConflict("The specification is not the one
the answer produced.")`. No change to the driver, `Clarifications.answer`,
`Advance` or the task edges; no new error type, reason, event or state;
no contract change. Adopted because it refuses each original failure
and passes the ordinary answer and its identical replay unchanged.

### Raw results and delivered results

`test_accepted_clarification_uses_the_specification_its_answer_produced`
(`tests/integration/test_workflow_clarification_receipts.py`, receipts)
runs on both stores. It prints one `RAW-L1` record per case: the
answer's returned revision, the resume's return or refusal, and the
delivered state before and after (task states, the task's specification
revision, outcome, delivery, run revisions, question state, stored
specification revisions with their author and fields, checkpoints, and
the sufficiency decision evaluated afterwards).
- **Red at `a22bfbf`:** 4 failed (`answer`, `author`, `content`,
  `spec-author`), 1 passed (`ordinary`), on each of SQLite, PostgreSQL 14
  and 19.
- **Green at the correction:** 5 passed on each store. Each faulted case
  raises the new conflict; task, run, question and checkpoints are
  unchanged.
- **Positive control.** The ordinary answer and its identical replay
  return the same revision 2; the resume moves the task to `enriching`
  on it, the question becomes `answered`.

Observation, no change: the sufficiency check reads the
`task-specification` pointer that the answer sets, not the task's own
pointer. After the correction, a direct evaluation in B6 still returns
`not_applicable`, although the workflow refuses to advance and the task
stays `waiting_human` on revision 1.

Mutation trials, on SQLite and PostgreSQL 19 over the whole receipts
module (36 items). Controls passed 36 of 36 before the first trial and
after the last; rows are in `wp-13-action-mutations.md`.

## Another principal's query, signal and cancel (210.4, M-1; ruled correction)

### Trigger, expected and observed

* **Trigger.** Reported by the Reviewer at `bea87aa` (finding M-1). A
  second principal of the same tenant, admitted by policy for workflow
  access, calls `query`, `signal` and `cancel` on a run it did not start.
* **Expected.** `PolicyDenied` for each call, before any replay or
  change, as `reopen` already does; the run, its operation and its
  receipts unchanged. The owner's own calls still work. `acquire` stays
  a coordinator call.
* **Observed at `b0b9756`** on SQLite, PostgreSQL 14 and PostgreSQL 19,
  identically: `query` returned the run's operation (`running`), `signal`
  was accepted and `cancel` cancelled the run.

### Raw and delivered results

`test_engine_refuses_another_principal_of_the_tenant`
(`test_workflow_authority.py`) prints one `RAW-M1` record: the raw return
or exception of each call by the stranger, and whether the stored run,
operation, task and receipts are unchanged (the delivered state).
- **Red at `b0b9756`:** `{"query": {"returned": "running"}, "signal":
  {"returned": null}, "cancel": {"returned": "cancelled"}}`, stored state
  changed. The kit (`test_public_workflow_kit[local]` and `[sample]`) also
  failed: 3 failed, 1 passed on each store.
- **Green at the correction:** 4 passed on each store; each call raises
  `PolicyDenied` and the stored state is unchanged.
- **Positive control.** In the same test, the owner then queries,
  signals once and cancels; the operation ends `cancelled` with one
  receipt. The kit's own steps, run by `Example.context`, are the second
  control.
- **Temporal.** `test_temporal_client_addresses_only_the_callers_own_workflow`
  passes at `b0b9756` and at the correction: the client's workflow
  address is a digest of tenant, principal and run, so the stranger's
  three calls reach another address and raise `StorageConflict`, with no
  call on the owner's workflow (`RAW-M1-TEMPORAL`). Removing the
  principal from the address fails it (mutation record).

### Failure and containment

* **Failure.** The Temporal v1.26.2 searches already recorded (see
  *Stored release disagrees with the reviewer's command*) load the
  record named and check it before use; they do not cover caller
  binding. A search for that stage read
  [the default authorizer](https://github.com/temporalio/temporal/blob/v1.26.2/common/authorization/default_authorizer.go#L55-L95)
  of Temporal v1.26.2 (search terms: `temporal authorizer namespace
  role`). It authorises by namespace and role, never by the principal
  that started the workflow, so a second writer of the namespace may
  query, signal and cancel. The binding to the run's principal is the
  host's, and is made here in the local engine and, for Temporal, by
  the per-principal address.
* **Containment.** The check reads the run first and compares the
  stored principal with the caller's before the idempotency replay, so
  a stranger's key can neither replay nor record anything.
* **Limits.** A principal who shares the run principal's identifier is
  the run principal; separation of roles inside one principal is policy.

### Adopted under ruling 210.4

`Local.query`, `cancel` and `signal` (`adapters/workflow/local.py`) read
the run and raise `PolicyDenied` when `run.principal` differs from the
caller, before the replay. `Example` in `eaief.ports.testing.workflow`
gains `stranger`, and `check_behaviour` requires the stranger's three
calls to be refused with nothing changed. The repository example and
the sample plugin supply it.

The first sweep of all workflow modules after the change, on SQLite,
gave 4 failed and 303 passed. The M-1 red and green records had run
only the M-1 tests. The failures were in the subprocess worker of
`test_workflow_processes.py`: it queried (`recover`) and cancelled
(`intermediate`) as the coordinator. These are test-harness calls; in
the product the only cancel path, `Tasks.cancel`, passes the requester,
and recovery does not query. The worker now receives the requester for
those two calls and keeps the coordinator for leasing and resuming. The
process module then passed in full on each of SQLite, PostgreSQL 14
and PostgreSQL 19. No refused history is a product
history, so 210.4.5 did not apply.

Gate 195.8 for 3b-2c-4 found that the kit's stranger `cancel`
(`adapter.cancel` in `ports/testing/workflow.py`) broke the execution
boundary guard, which allows a `cancel` call in that file only on
`resumed` (`tests/contract/test_execution_boundary.py`). The guard is
unchanged. The stranger's `cancel` moved to `resumed` on the second
run while its timer is pending, and the kit requires that the run's
status and the timer are unchanged afterwards; `query` and `signal`
stay on the first run. With the principal comparison in
`Local.cancel` removed, `tests/contract/test_workflow_engine.py` gave
2 failed on SQLite (`test_public_workflow_kit[local]` and `[sample]`);
restored, the kit, layer and boundary modules passed on SQLite,
PostgreSQL 14 and PostgreSQL 19.

## Superseded review release before the raw read (210.6.1, L-2; ruled correction)

* **Trigger.** Finding L-2 at `bea87aa`: `Reviews.released` checked
  supersession only after the raw read.
* **Expected.** A superseded delivery is refused before the reader is
  called and before its policy decision is written.
* **Observed at `b0b9756`.** The reader was called once, and the
  release was refused only afterwards. The test stops at that assertion,
  so the decision row was not counted at `b0b9756`.
* **Change.** The escalation check runs in the first transaction, before
  the raw read; the second check after the read is kept.
* **Records.** `test_superseded_release_is_refused_before_the_raw_read`
  prints `RAW-L2` (reader calls and the refusal) and asserts the policy
  decision rows. Red at `b0b9756`: 1 failed on each store (`read` 1).
  Green: 1 passed on each store, `read` 0 and no new decision row. Positive control: the
  release of the current delivery, read once.

## Cancelled and failed endings under m27 (210.6.2, L-3)

The embedded `cancelled` case is now rebuilt from the store by
`cancelled_history` (`tests/oracles/workflow_history.py`): the
operation and task end `cancelled`, revisions are contiguous, no
outcome or delivery is set, the checkpoints follow the stage chain, the
audit chain verifies, and every task edge is linked; the one edge that
no checkpoint links is the stop edge of the cancel write.

Trial m27 (the outbox append of the transition event removed in
`records.py`) ran over the seven runs of the audit claim on SQLite and
PostgreSQL 19, with the worker correction of M-1 applied. Controls
passed 14 of 14 before and after.

| Run | SQLite | PostgreSQL 19 |
|---|---|---|
| `test_embedded_analysis_uses_the_gate_and_one_budgeted_call[cancelled]` | detected | detected |
| `test_cancellation_withdraws_worker_and_replays_only_the_same_reason` | not detected | not detected |
| `test_kill_between_validation_and_cancellation_rolls_back_both_edges` | not detected | not detected |
| `test_cancel_undeclared_reconciliation` | not detected | not detected |
| `test_deadline_does_not_strand_an_intermediate_revision[scoped-blocked]` | not detected | not detected |
| `test_deadline_does_not_strand_an_intermediate_revision[retry_wait-enriching]` | not detected | not detected |
| `test_settled_mismatch_at_limit[deadline]` | detected | detected |

The five undetected runs check the task history (states, reasons and
revisions) and the operation, not the transition events. The earlier
statement that each checks its own edges and audits is corrected by
this table. A first run of the trial, before the worker correction,
gave the same result for the other six runs; the kill test then failed
in its control as well and is taken from the second run only.

## Stage spans and per-stage notices (210.3, 211; H-1)

The first three subsections record the stop under 210.3.8 at `42bbf33`.
Ruling 211 answered it; the rest records what was built under 211.

### Trigger, expected and observed

* **Trigger.** Finding H-1 at `bea87aa`: no stage emits a span, and the
  per-stage notices are not asserted against the registry.
* **Expected (210.3).** One span per executed stage attempt, and per
  attempt exactly the notices its `STAGES` row declares, the attempt
  taken from stored state.
* **Observed (probe at `b0b9756`, before any span code).** The seven
  reference runs (`supported`, `041-statement`, `041-positive-statement`,
  `s2-earlier`, `s2-clarify`, `s2-missing`, `action-approved`) were run on
  SQLite and PostgreSQL 19 with a test-only spy on the outbox append
  and on the stage driver, giving each notice the stage attempt in
  which it was appended. The two stores gave identical results.

### Raw and delivered results

Raw: the spy's (phase, notice type) list per run, and the stored
checkpoints with the events they link. Delivered: the stored notices
and checkpoints, unchanged by the probe.

- **Declared but never emitted**, in every reference run that executed
  the stage: RUN-03 `task.received` (emitted at intake, before RUN-03),
  `validation.completed`, `budget.changed`, `model.invoked`; RUN-04
  `requirement.changed`, `validation.completed`, `budget.changed`,
  `model.invoked`; RUN-05 `conflict.opened`; RUN-08, RUN-12, RUN-19
  `budget.changed`, `model.invoked`; RUN-11 `gate.evaluated` and
  `gap.changed` (also when it blocks with gaps in `s2-missing`; the gate
  notice is appended in RUN-05); RUN-17 `gap.changed`.
- **Emitted but not declared**: RUN-16 in `action-approved` appends
  `approval.approved_to_consumed`, `execution.queued_to_submitted`,
  `execution.submitted_to_business_completed` and
  `execution.business_completed_to_verified`; its row declares
  `receipt.observed` and `budget.changed`.
- **Stored attempt.** No checkpoint's `events` names a notice other
  than a task edge (for example `supported`: 13 checkpoints, 5 linked
  events, all edges), so the notices of an attempt cannot be taken
  from stored state.

Some of the missing notices depend on the branch (no model call or no
conflict in these scripts). RUN-11, RUN-03 `task.received` and the
RUN-16 transitions do not.

### Searches

* **Emission per stage attempt.** Search `RunActivity span attempt` in
  temporalio/sdk-python, read at
  [1.38.0, `execute_activity`](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/contrib/opentelemetry/_interceptor.py#L366-L381)
  and [its test](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/tests/contrib/opentelemetry/test_opentelemetry.py#L410-L421):
  one span per activity attempt, opened around the execution, and the
  test asserts the whole span tree, two `RunActivity` spans for an
  activity that fails once. Applicable: a span around each stage
  attempt in the driver, asserted as a multiset. Limit: the span is
  not tied to stored state; the attempt would come from the checkpoint.
* **Containment of a failing exporter.** Search `Exception while
  exporting Span` in open-telemetry/opentelemetry-python, read at
  [v1.46.2, `SimpleSpanProcessor.on_end`](https://github.com/open-telemetry/opentelemetry-python/blob/b70e79b4d8f7aa5f5f20f24c870bc1fad72b0244/opentelemetry-sdk/src/opentelemetry/sdk/trace/export/__init__.py#L116-L132)
  and [its test](https://github.com/open-telemetry/opentelemetry-python/blob/b70e79b4d8f7aa5f5f20f24c870bc1fad72b0244/opentelemetry-sdk/tests/trace/export/test_export.py#L132-L146):
  the exporter's exception is caught and logged, the span is counted,
  and the traced work is unaffected. The 13 December searches (*Unexpected
  stage failure (180.5)*, *Exact journal and audit correspondence*)
  cover what an exception may carry into a record, and are reused.

### Stop

210.3.8 names this stop: declared notices are never emitted and an
undeclared one is emitted by the product, and the attempt cannot be
taken from stored state. No span code was written and nothing is
published (210.8.4). Alternative for the Architect: (1) reconcile the
`STAGES` notices with what each stage emits, or rule which side moves
(RUN-03 `task.received`, RUN-05 and RUN-11 `gate.evaluated` and
`gap.changed`, RUN-16 transitions, the model and budget notices as
"when called"); (2) link every notice of an attempt in its checkpoint
(`Advance.events` already carries the edge), so the attempt is taken
from stored state; (3) then the span per attempt with a bounded,
contained export, as the two searches show.

### Ruling 211: the registry moves, emission does not

Each `STAGES` row in `src/eaief/engine/stages.py` now declares what the
built stage does:

* `notices`: the types every execution emits. `policy.decided` is first
  on every executed row (the stage's own authorization).
* `branches`: `(key, type)` pairs. A key comes from the closed set
  `BRANCHES` in the same module, each with a one-line meaning. Every
  executed row has `denied → audit.denied`.
* `edges`: the edge families the row takes (`task`; `task approval
  execution` on RUN-16 only).
* `within`: RUN-06, RUN-07, RUN-09 and RUN-10 are marked
  `within="RUN-08"` and declare nothing; 175.8 runs the round inside
  RUN-08.

Types no configuration of the built stage can produce left their rows,
with operations the stage never calls (RUN-04 now declares only
`profiles.select`).

### Justification table (211.2.4)

"always" means every execution that reaches the service work. Paths are
under `src/eaief/`, at the candidate head.

| Row | Type | Key or always | Producing write | Operation |
|---|---|---|---|---|
| every executed row | `policy.decided` | always | `services/policy/enforcement.py:375` | the stage's authorization (`intake.prompt`/`intake.envelope` for 01 and 02) |
| every executed row | `audit.denied` | `denied` | `services/policy/enforcement.py:378` | the same authorization, on deny |
| 01–21 with `task` | `task.<from>_to_<to>` | edges | `adapters/workflow/records.py:148` | the engine's fenced publication |
| 03 | `validation.completed` | always | `services/requirements/intake.py:70` | `specifications.submit_bound`, `specifications.from_prompt` |
| 03 | `task.received` | `task_created` | `services/task_intake.py:367` | intake `finish`, under the RUN-03 request key |
| 03 | `model.invoked` | `observation_stored` | `adapters/models/observations.py:187` | `specifications.from_prompt` |
| 03 | `budget.changed` | `ledger_changed` | `services/budget/accounting.py:117` | `specifications.from_prompt` (model budget) |
| 05 | `gate.evaluated` | `report_stored` | `services/requirements/gate.py:350` | `requirements.evaluate` |
| 05 | `gap.changed` | `gap_stored` | `services/requirements/gate.py:161` | `requirements.evaluate` |
| 08 | `gate.evaluated`, `gap.changed` | `report_stored`, `gap_stored` | `services/requirements/gate.py:350`, `:161` | `requirements.evaluate` in the round |
| 08 | `budget.changed` | `ledger_changed` | `services/budget/accounting.py:117` | `ledger.accounted_call` |
| 08 | `model.invoked` | `observation_stored` | `adapters/models/observations.py:187` | `retrieval.execute` with an embedding provider |
| 12 | `context.projected` | `package_stored` | `services/context/publication.py:129` | `context.project` |
| 12 | `budget.changed` | `ledger_changed` | `services/budget/accounting.py:117` | `context.project` (remote count) |
| 13 | `context.projected` | `package_stored` | `services/context/publication.py:129` | `context.reopen`, `context.project` (rebuild) |
| 13 | `model.invoked`, `budget.changed` | `observation_stored`, `ledger_changed` | `adapters/models/observations.py:187`, `services/budget/accounting.py:117` | `calls.complete_context` |
| 14 | `model.invoked`, `budget.changed` | `observation_stored`, `ledger_changed` | as for 13 | `calls.complete_context` |
| 14 | `plan.proposed` | `plan_stored` | `services/planning/service.py:145` | `planning.propose` |
| 14 | `plan.validated` | `plan_validated` | `services/planning/service.py:202` | `planning.validate` |
| 16 | `approval.<from>_to_<to>` | edges | `services/approvals/decisions.py:123` | `broker.submit` (consumes the approval) |
| 16 | `execution.<from>_to_<to>` | edges | `services/execution/journal.py:179` | `broker.submit`, `broker.reconcile` |
| 16 | `receipt.observed` | `receipt_stored` | `services/execution/broker.py:1088` | `broker.submit`, `broker.reconcile` |
| 16 | `budget.changed` | `ledger_changed` | `services/budget/accounting.py:117` | `broker.request` (tool budget) |
| 18 | `context.projected`, `model.invoked`, `budget.changed` | `package_stored`, `observation_stored`, `ledger_changed` | as for 13 | `context.project`, `calls.complete_context` |
| 19 | `validation.completed` | always | `services/verification/gate.py:444` | `gate.release` |
| 19 | `result.released` | `released` | `services/verification/gate.py:448` | `gate.release` (released or qualified) |
| 19 | `gap.changed` | `gap_stored` | `services/requirements/gate.py:161` | `gate.release` through `verification_gaps` |
| 19 | `model.invoked`, `budget.changed` | `observation_stored`, `ledger_changed` | as for 13 | `gate.release` with a budgeted verifier |

RUN-04, RUN-11, RUN-15, RUN-17, RUN-20 and RUN-21 declare only
`policy.decided`, `denied` and their task edges.

### Design-note row and built row (211.2.5)

| Row | Design note | Built | Reason |
|---|---|---|---|
| 03 | M/B "?" | branches `observation_stored`, `ledger_changed` | only `from_prompt` calls a model |
| 03 | `task.received` | branch `task_created` | written by intake `finish`, which is RUN-03's execution; a replay writes none |
| 04 | `profiles install_configured/derive`, `requirement.changed`, `validation.completed?`, M/B? | `profiles.select`, no notice beyond P and T | the stage reads the installed profile; install and derivation are host operations (known limitation) |
| 05 | `conflict.opened` if created | not declared | `requirements.evaluate` creates no conflict; `conflict.opened` is written only by catalogue derivation (`services/catalog/conflicts.py:147`) |
| 06, 07, 09, 10 | own rows | `within="RUN-08"`, nothing declared | the round runs inside RUN-08 (175.8) |
| 08 | B, M if provider invoked | plus `gate.evaluated`, `gap.changed` branches | the round's gate re-evaluation is RUN-08's execution |
| 09, 10 | `conflict.opened` on creation | none | done within RUN-08; resolution creates no conflict |
| 11 | `gap.changed`, `gate.evaluated` | none | RUN-11 reads the stored report; the writes are in RUN-05 and RUN-08 |
| 15 | A, X if edge | task edges only | the approval is decided by a host command; consumption and execution are in RUN-16 |
| 16 | A, X, `receipt.observed`, B | as designed | — |
| 17 | `gap.changed` when stored | none | `broker.disposition` stores no gap in the built path |
| 19 | `validation.completed`, `result.released` for released/qualified, B/M? | plus `gap.changed` branch | `verification_gaps` stores gaps during release |

### Spans (210.3.2 to 210.3.6, 211.5)

* `stage_spans` in `src/eaief/services/task_spans.py` resolves one
  `Telemetry` plugin from `eaief.telemetry` by `Runtime.telemetry`
  (default `logging`); an unknown name is a `ConfigurationError`.
  `src/eaief/engine/runtime.py` calls it, so the engine imports only
  services (`tests/contract/test_layers.py`). The enforcer is not wired.
* `src/eaief/services/task_spans.py` (`StageSpans`) is the one helper.
  `record` buffers a `TelemetryPoint` without I/O; `flush` exports under
  one deadline of `Runtime.telemetry_seconds`, shielded, through
  `bounded_export`, which the enforcer's failure report now shares
  (`services/policy/enforcement.py`).
* The stage wrapper `Tasks._prepare` times each preparation and records
  the span in `finally` with the stored attempt and the outcome
  (`advanced`, `waiting`, `completed`, `closing`, `cancelled`, or the
  error class from `eaief.kernel.errors`). `_work` flushes when the
  engine call returns, also on an exception; `serve` flushes after each
  tick. (At `5ef2831` the wrapper also flushed before each preparation;
  ruling 217 removed that flush, see *Span export inside a stage's
  deadline (217; F-1)* below.)
* `Tasks.create` records RUN-01 and RUN-02 after intake's transaction
  commits, only when intake wrote them (`Intake.fresh`), attempt 1,
  and flushes when it returns.
* Nothing in `adapters/workflow` or in plugins emits; the port is
  unchanged.

### Tests and records

* `tests/oracles/stage_notices.py` is the observer (outbox append, the
  driver's `_resume`, the stage wrapper, intake `begin` and `finish`,
  store transaction entry and exit, the span exporter) and the expected
  side (`STAGES`, the pipeline, the scenario, stored records other than
  the outbox).
* `tests/integration/test_workflow_spans.py` (part `workflow-spans`;
  the four tests moved there from `test_workflow_runtime.py` under
  rulings 212.3.3 and 213):
  - `test_stage_spans_and_notice_types_follow_the_registry` over the
    seven reference tasks: exact span multiset, no export inside a
    transaction, the 144.19 content search, the per-stage type sets
    (211.4) and no disappearance (211.2.6). `s2-clarify` is the
    suspension and wake: RUN-11 waits, and a new engine resumes the task
    under the original trace; `action-approved` waits at RUN-15;
  - `test_stage_spans_keep_the_trace_and_stored_attempt_across_restart`;
  - `test_stage_spans_record_a_retry_and_a_failed_stage`;
  - `test_a_failing_span_exporter_changes_nothing` (control, raising,
    hanging).
* `tests/contract/test_workflow_engine.py`: branch keys in the closed
  set, branch types in the catalogue, round-internal rows name an
  executed pipeline row.
* Red at `42bbf33` with the new test files copied in: 12 failed on
  SQLite, 12 on PostgreSQL 14 and 19 (no spans, no `spans` attribute).
  The first PostgreSQL 19 red attempt stalled in the SQLite
  `s2-clarify` cell at `42bbf33` and was re-run with the PostgreSQL
  cells only; the stall did not occur at the candidate. Green at the
  candidate on all three stores. Contract test: red 1, green 1, each
  store.
* Mutation rows 1 to 10 of 210.3.7(f) and 211.4.5 are in
  `docs/development/wp-13-action-mutations.md`; all ten were detected
  on both stores.
* The full default suite at the first gate head found one failure the
  H-1 records had not run: `test_resume_full_pipeline[RUN-01]` in
  `tests/integration/test_workflow_interruptions.py`. `Intake` gained
  `fresh`, a boolean, and the subprocess worker (`tests/workflow/restart.py`)
  rebuilt every field of the printed binding as a `Ref`, so the worker
  raised `TypeError` before RUN-03. Product code was not involved. The
  worker now keeps the fields that are not references. Red: the SQLite
  cell in the full suite, and both cells on PostgreSQL 19. Green:
  `test_resume_full_pipeline` on SQLite, PostgreSQL 14 and 19.

### No disappearance (211.2.6)

For each of the seven reference tasks every design-table type whose
condition holds in the stored records appears in the task's history.
No service defect was found; the stop did not apply.

## Span export inside a stage's deadline (217; F-1)

### Trigger, expected and observed

* **Trigger.** Finding F-1 (medium) of the Reviewer's delta review of
  `5ef2831`, upheld by
  [ruling 217](https://github.com/FBAMBOO/eaief-product/pull/86#issuecomment-7894183949).
* **Expected (210.3.5, 217.3.1).** No export is awaited between the
  adapter's entry into a stage and the return of the adapter call, so
  an exporter's time is never charged to a stage, and one engine call
  waits for telemetry at most one `telemetry_seconds`.
* **Observed at `5ef2831`.** `prepare` began with
  `await self.spans.flush()`. The adapter calls `stage.prepare` inside
  `anyio.fail_after(stage_seconds)` and then compares the clock with the
  stage's expiry (`adapters/workflow/local.py`, `_resume`). A hanging
  exporter therefore spent the next stage's deadline: up to one budget
  per stage, and the stage failed when the budget reached its limit.
  Removing that flush (the Reviewer's h16) left every committed test
  green, so no test guarded it.

### Raw and delivered results

The original failure is the Reviewer's trial `test_probe_budget_with_control`
(stage limit 3 s, span budget 3.0 s, an exporter that never returns),
with its control (the same run with an exporter that returns at once).
It was copied into a scratch module, run with `-k sqlite` or
`-k postgres` against a fresh PostgreSQL server per run, and never
committed; 217.4.1 keeps it out of the suite because the control leaves
about half a second of stage time. Raw: the flushes that held spans and
their durations, the exporter awaits, the stored checkpoints that did
not advance. Delivered: the task's state and outcome and the scenario
oracle's verdict. The three stores gave the same results.

| Head | Exporter | Raw: flushes (max s, sum s), exporter awaits, checkpoints not `advanced` | Delivered |
|---|---|---|---|
| `5ef2831` | control | 12 (0.0, 0.0), 13, RUN-21 `completed` | `completed`/`released`, passed |
| `5ef2831` | hang | 3 (3.004, 9.01), 3, RUN-04 attempt 1 `failed` | `failed`, oracle failed |
| candidate | control | 2 (≤ 0.001, ≤ 0.001), 13, RUN-21 `completed` | `completed`/`released`, passed |
| candidate | hang | 2 (3.004, 6.008), 2, RUN-21 `completed` | `completed`/`released`, passed |

At the candidate the hanging exporter costs `create` one budget and
`run` one budget, outside every stage; the stages' timings are those of
the control.

### Searches

* **At the point of failure: how the exporter's time reaches the
  stage.** Reused from *Stage spans and per-stage notices (210.3, 211;
  H-1)*: OpenTelemetry Python's `SimpleSpanProcessor.on_end` (v1.46.2)
  exports on the path that ends the span, so the exporter's time lands
  in whatever deadline encloses that path; Temporal's interceptor
  (1.38.0) opens the span around the activity execution. The flush at
  the start of `prepare` was that pattern inside `fail_after`. Producing
  the correct result at that point means awaiting nothing there:
  `record` already buffers without I/O.
* **At the point of containment: keeping the exporter off the caller's
  path.** Two implementations read for this entry:
  - open-telemetry/opentelemetry-python at v1.46.2
    ([`BatchProcessor`](https://github.com/open-telemetry/opentelemetry-python/blob/b70e79b4d8f7aa5f5f20f24c870bc1fad72b0244/opentelemetry-sdk/src/opentelemetry/sdk/_shared_internal/__init__.py#L175-L243),
    used by `BatchSpanProcessor.on_end`). Technique: `emit` only
    enqueues and a daemon worker thread exports. Limits: it needs a
    background worker, which 217.3.4 leaves to the exporter of WP-18;
    `force_flush` is a blocking call on the caller that does not use its
    timeout (lines 238 to 243), and the export timeout is not passed on
    (lines 100 to 102).
  - open-telemetry/opentelemetry-python-contrib at `f591f05`
    ([AWS Lambda instrumentation](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/f591f054f9db7cde2e5508f430615ff04191d199/instrumentation/opentelemetry-instrumentation-aws-lambda/src/opentelemetry/instrumentation/aws_lambda/__init__.py#L355-L418)).
    Technique: the handler runs to completion with its exception held,
    then the tracer provider flushes once with `flush_timeout`, the
    meter provider gets only what remains of the same budget, and the
    handler's exception is raised afterwards: export after the unit of
    work returns, one budget for the unit. This is the adopted design.
    Limits: its test
    ([`test_lambda_no_error_with_invalid_flush_timeout`](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/f591f054f9db7cde2e5508f430615ff04191d199/instrumentation/opentelemetry-instrumentation-aws-lambda/tests/test_aws_lambda_instrumentation_manual.py#L370-L394))
    checks only that the span arrives, not where the flush runs or how
    long it waits; and the bound holds only if the provider honours its
    timeout, the limit F-3 records for an exporter that ignores
    cancellation.

### Change and why it was adopted

* `Tasks._prepare` no longer flushes. The remaining flushes are after
  the adapter call has returned or raised: `_work` at the end of `run`,
  `resume` and `recover`; `serve` after each tick; `create` after
  intake's commit. Each holds one deadline of `telemetry_seconds` for
  its whole batch, so one engine call (one tick of `serve`) waits at
  most one budget with an exporter that honours cancellation. No port,
  contract or configuration change; the workflow plugin is untouched,
  so the rule holds for any plugin.
* Adopted because it removes the exporter from every stage deadline
  (the trial above), keeps the spans and their multisets (the span
  tests and rows h01, h04, h05a, h08m and h14 are unchanged on three
  stores), and answers F-2 with the same change. Not taken: a rule
  tying `telemetry_seconds` to `stage_seconds` (217.3.3) and a
  background export task (217.3.4).
* Committed tests in `tests/integration/test_workflow_spans.py`
  (part `workflow-spans`), on SQLite and PostgreSQL:
  - the stage observer (`tests/oracles/stage_notices.py`) wraps the
    adapter calls that run a stage (`advance`, `resume`, `tick`) and the
    stage entry (`_resume`), and records every export that starts, or is
    still pending, between a stage's entry and the return of that call.
    The registry test asserts none over the seven reference runs, as do
    the restart and retry tests. No wall-clock margin is involved;
  - `test_one_engine_call_waits_for_its_spans_once_within_one_budget`:
    with a hanging exporter and a 0.2 s budget, the `run` call of
    `041-positive-statement` makes exactly one flush holding its eleven
    spans, awaits the exporter once, and that export's deadline is the
    one this flush set.
* F-6.1: `tests/resilience/test_policy_failure_telemetry.py` gains
  `test_caller_cancelled_during_the_failure_export_receives_the_cancellation`.
* F-6.3: with the leak mutation in place, the content search at
  `5ef2831`, run on its own before the key-set check, found a leaked
  subject in all seven reference runs but a leaked objective only in the
  three `s2-*` runs, where the objective is the prompt; in
  `supported`, `041-statement`, `041-positive-statement` and
  `action-approved` only the key-set check failed. The search now covers
  the objective, subjects, constraints, criteria, ambiguity questions
  and field values, and every attribute key and string value as well as
  the serialised point, and runs before the key-set check. Both leaks
  now fail the search itself in every run whose test searches.
* Mutation rows, on SQLite, PostgreSQL 14 and 19, are in
  `docs/development/wp-13-action-mutations.md`, *Span export after the
  adapter call (217.4)*.

## Cancellation after the pipeline changes (#137 and #144, rulings 331 and 332)

### Trigger and expected boundary

An English embedded inspection opens a run, proposes an action and reaches a durable
boundary. A replacement engine uses the same store with a different pipeline digest.
In one series only `tick_seconds` changes from 10 to 11. In the other, the replacement
has actions disabled. The old run keeps its original digest. The replacement must
neither run a stage nor infer that an action is settled from the absence of a
settlement stage in its **own** configuration. A request to stop execution may be
recorded. Cancellation should remain possible where there is nothing to settle.
At `0288b12` it is refused in three such cases (#149): an embedded review
wait without actions, validation after verified settlement, and validation or
reconciliation in a custom pipeline that never declared settlement.

The [original investigation](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8291378977)
used `5e6959e`. The regression cases in `test_cancel_after_pipeline_change` use
the same stage boundaries, controlled clock, real broker and an independent
simulator ledger on SQLite and PostgreSQL 19. All operations were running on
handover. The following are observations before containment.

| Task at handover | Stored evidence | Cancellation by the replacement |
|---|---|---|
| `executing` | Broker returned verified with receipt. Interrupted before RUN-16 published. | First cancel withdrew the lease and recorded `cancel_requested`. The reply remained running with problem `cancelled`. A new key met the outstanding execution conflict. |
| `cancel_requested` | Same gap, first cancel already recorded by the opening engine. | Replay returned the original operation. A fresh key met the same conflict. |
| `reconciling` | RUN-16 published. Lost reply, `unknown_effect`, no receipt. | Incompatible pipeline. |
| `validating` | RUN-16 published. Verified with receipt. | Incompatible pipeline. |
| `blocked` | Approval revoked before queue. Refused request, no execution. | Cancelled, deadline timer cancelled. |
| `awaiting_approval` | Open question before dispatch, no execution. | Cancelled, human timer and step cancelled. |
| `reconciling` or `validating`, actions disabled on replacement | Same dispatch evidence as above. | **Both incorrectly closed.** A cancelled operation was returned and the task and operation were stored as cancelled. |

In each mid-action case the simulator recorded one submission and one effect.
It recorded zero of each in both controls. A missing workflow checkpoint can
coexist with a real effect. A verified execution for the wrong round, or a verified
parent with a pending reversal, cannot justify closure either. See the earlier
[deadline investigation](#cancellation-and-deadline-while-an-execution-is-outstanding),
[settlement declaration](#dispatch-and-settlement) and
[proposal substitution](#binding-a-dispatch-to-the-proposal-of-its-round-198).

### Cause and containment

`Local._pending_disposition` returned early when the replacement had no settlement
stage. For the two affected states this bypassed the digest check. `Changes.stop`
protects `executing` and `cancel_requested`, leaving the other two states dependent
on that earlier check. The journal survived the incorrect closure. The disabled
task view also omitted the pending reference.

Check the state first, then the digest, then whether this pipeline declares
settlement. A mismatched digest now raises `Incompatible pipeline.` before
withdrawal, timer changes or publication. Both the task service and direct
workflow cancel use this check. Both disabled rows failed on both stores in the tests-only commit
`3b1090c` and passed with the guard in `2c79436`. The other six rows kept their outcomes,
including
`Reconcile outstanding execution before ending a task.` on the fresh second cancel. Same-pipeline cancellation without declared settlement still works.

On refusal the workflow position, execution, receipts and checkpoints stayed
unchanged. No result was delivered, no new submission or effect appeared and the
audit chain verified. Recovery of each due held run reported `storage-conflict`
immediately and again after 30 simulated days. The two cancelled controls left
the due set. Access decisions, audit records and budget sweeps have their own
writes. An unchanged workflow does not imply a read-only recovery pass.

### Earlier definitions and administrative termination

The two parallel searches for ruling 331 covered completing work after changes
and ending it without running more work. These are readings of source and tests.

**Finishing across a change**

* [temporalio/temporal at 22c7b92](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/workflow/mutable_state_impl.go#L10633-L10649) refuses to redirect a pinned workflow. [No eligible poller](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/tests/versioning_3_test.go#L73-L96) and [completion through an activity](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/tests/versioning_3_test.go#L241-L284) illustrate both sides. Keeping a compatible worker supports a drain. Pinning alone leaves stranded runs when that worker disappears.
* [dbos-inc/dbos-transact-py at d4418f4](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L6741-L6774) conditionally requeues pending work on the dead executor without replacing its version. [Changing the function](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_dbos.py#L2236-L2308) leaves it queued on the old version. With a deliberately shared version, [patch markers](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L7678-L7702) and [old and new histories](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_patch.py#L18-L94) distinguish branches by durable evidence. This requires maintained semantics. A missing checkpoint alone cannot tell EAIEF whether a submission happened.

**Ending without continuing**

* Temporal [checks the live target](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/api/terminateworkflow/api.go#L45-L75), [fails any started workflow task and appends termination with reason, details, identity and links](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/workflow/util.go#L128-L155). The [in-flight Nexus test](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/tests/nexus_workflow_test.go#L586-L648) retains scheduling, omits late completion and checks one handler call and cleared tasks. This is a specific operation implementation. An external effect can survive closure.
* DBOS [changes status and clears ownership](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/dbos/_sys_db.py#L2061-L2103). [Cancellation between steps](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_workflow_management.py#L38-L99) and [after the last step](https://github.com/dbos-inc/dbos-transact-py/blob/d4418f43ce306b8538d2f45772f19480c263977d/tests/test_workflow_management.py#L179-L219) withhold success and preserve recorded work for explicit resume. The old worker can still be exiting. EAIEF needs the broker journal for the gap before a step is recorded and must keep a cancelled task closed.

### Choice and limits

[Ruling 332](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8291493030)
separates this containment from the later settlement design.

* **B, settlement from recorded evidence**, was chosen because it can use existing
  authority and journal evidence without invoking a foreign stage. A later card
  will recognise built-in checkpoint layouts using numbered descriptors in code,
  check the current journal in the writer and share the evidence reader with
  the task view. Unknown layouts and unproved dispositions must remain held.
  The reader and the task view correction are outside this change.
* **A, administrative termination**, would create a new permission and a lasting
  obligation to account for an unresolved effect. No release carries these runs.
  The next contract decision tracks this in #145. For now retain the opening
  engine and reconcile with the broker where possible.
* **C, a pre-upgrade check**, can warn or block before the change. It cannot
  settle an existing run. Who freezes writes and whether the check is mandatory
  belong to WP-19 (#146).
* **D, retaining the existing behaviour**, would leave the unsafe closure in #144.

These trials changed configuration on one Linux code and schema revision at a
time. They did not exercise a binary or schema migration, a mixed worker fleet,
a real instrument, or the upstream suites. The lost reply in the original
SQLite control could be reconciled by status and readback using the opening
configuration. That does not establish a way to settle every queued or
permanently unknown action. Recovery ordering and audit growth are unchanged.

At `0288b12` a replacement without actions refuses all three histories above
with “Incompatible pipeline.” The opening version can still cancel them. The
[review of #147](https://github.com/FBAMBOO/eaief-product/pull/147#issuecomment-8293982667)
confirmed this on SQLite and PostgreSQL 19. This is a limit of the containment.
[Ruling 335, supplement 1](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8294178004)
keeps the custom history outside the built-in layouts (#151).

## Cancelling from a stored disposition (#137 and #149)

[Ruling 335](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8294124907)
and [supplement 1](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8294178004)
apply to the four states at the action boundary. The tests use an English embedded
inspection, a controlled clock and the simulator's own database. The opening
engine hands over to one with a different tick interval or with actions disabled.
The expected result in each positive row is a cancelled operation once, no stage
invocation and no delivery. Each row first exercised the same request on the
preceding product revision on SQLite and PostgreSQL 19.

| Trigger | Before the path was enabled | Result with proof and result without it |
|---|---|---|
| Approval revoked before queueing. RUN-16 published the proposed request as refused | Held | Closed with the request digest. A conflicting execution link held it. |
| Verified effect before RUN-16 published, in `executing` or already `cancel_requested` | Held | Closed with the proposal and execution. A fresh first cancel wrote both task edges in one transaction. Replay of the earlier key returned its running reply. Withholding the receipt kept the run open. |
| RUN-16 published, in `validating` or `reconciling` after a lost reply | Held even after verification | One submission and one effect. Recovery reported the unknown effect twice. Independent reconciliation supplied the missing readback and a fresh request closed it. Both replacement configurations gave the same results. |
| A reversal linked after the parent was verified | Held after reversal | The queued child prevented closure and appeared in the view. The verified child with its own matching receipt permitted closure. |
| Validation before or during human review without actions, or after RUN-17 settled an action | Held | The structural analysis path closed in both positions. An unresolved approval prevented it. Post-settlement validation still required the receipt. |
| A worker paused before submission | Held even after a broker stop | An empty lookup and a durable queue were each held. A journalled pre-submit cancellation allowed closure. The late worker could not submit. |
| Deployment-defined stages with no declared settlement | Incompatible pipeline | Still refused, with the same work position and two reported sweeps (#151). |

The shared reader compares the numbered analysis and action layouts with the
run revisions, stage bindings and task digests. It reads the current proposal,
intent, dispatch if published, execution journal and reversal links inside
the authorised writer. The view is no authority to close. A successful closure
records its references and digests in the existing change audit. A refusal
leaves task and operation heads, due time, lease, timer, human step, key and
task event stream unchanged. Policy checks may still be audited.

### Investigation at submission and containment

The [investigation of #137](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8291378977)
covers version pinning and termination. Two further source and test searches ran
together. No upstream code was copied or run.

* At submission, Kubernetes [apimachinery at f063842](https://github.com/kubernetes/apimachinery/blob/f063842c6ab9ac1e4c4cc55a48cfc4daa74407c9/pkg/api/validation/objectmeta.go#L336-L343)
  checks the **old** deletion timestamp when validating the update. It rejects
  a newly added finalizer even if the caller saw an earlier state. The
  [tests](https://github.com/kubernetes/apimachinery/blob/f063842c6ab9ac1e4c4cc55a48cfc4daa74407c9/pkg/api/validation/objectmeta_test.go#L368-L405)
  allow removal and additions before deletion. This guards metadata. It cannot
  recall an external effect. Here the broker must check the journal again under
  the target claim before allowing a late worker to send.
* At containment, Kubernetes [client-go at 1bb406b](https://github.com/kubernetes/client-go/blob/1bb406b789ffb5f131e72ac1f1678f03f1031f1f/tools/cache/delta_fifo.go#L369-L385)
  requires population and a drained initial batch. Its [tests](https://github.com/kubernetes/client-go/blob/1bb406b789ffb5f131e72ac1f1678f03f1031f1f/tools/cache/delta_fifo_test.go#L880-L943)
  distinguish a fresh empty queue from an observed empty list. A queue can
  change again. Here a bound analysis history establishes the absence of an
  action stage, and the writer independently checks for conflicting records.
  A missing execution on an action path cannot establish that absence.

### Limits

The tests use one code and schema revision per trial and a simulated late
worker. They establish neither compatibility with arbitrary binaries nor a
generic declaration for custom stages. A new built-in layout requires its own
descriptor. The digest check on acquisition and the ordering of recovery
remain unchanged. A permanently unprovable action can remain due (#148).
No upstream test suite, real instrument or site data was used.

## Reading and cancelling across pipeline versions (#137, correction round)

[Ruling 338.3](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8297471529)
addresses four findings from the [review of #152](https://github.com/FBAMBOO/eaief-product/pull/152#issuecomment-8297423448).
The baseline is `d733700`. The checks use synthetic English tasks on SQLite
and PostgreSQL 19. They vary what the store returns for the missing or
misdirected records, leaving the underlying immutable rows intact.

| Trigger | Expected | Observed at the baseline | Correction and control |
|---|---|---|---|
| Custom validation stages or one missing RUN-08 checkpoint position | Return the stored task and operation, with no pending execution. Refuse cancellation. | Both replacement configurations refused the read with “Incompatible pipeline.” | An unrecognised history now has an explicit empty recognition result. Both configurations read the stored view. The writer still refuses the same request. A recognised lost reply still has a pending execution. |
| Plan revision 2 proposed after dispatch under revision 1 | Accept a verified effect and show an unknown effect as pending, as on the opening engine. | The verified action stayed open and the unknown effect had no pending reference. | The reader follows the intent's exact plan revision and checks its task. The opening writer reached the first cancellation edge for the verified effect. The test interrupted it there to let the replacement close the same run. Both held the unknown effect until reconciliation. |
| Journal position 3 missing, position 4 naming another execution or execution revision 2 missing | Hold the task and identify the pending execution, including a reversal. | Ten of twelve cases allowed cancellation. The two missing reversal revisions prevented cancellation but hid the reversal. | Every position from 1 through the head must have its execution revision and a journal entry naming that revision. The same entries supply the receipt and pre-submit checks. Restoring the complete history allowed cancellation in each case. |
| RUN-09 added to the engine's action list in an isolated copy | Fail the guard and name the affected descriptor. | The guard repeated the old formula and passed. | The guard compares both built pipelines with their descriptors. The temporary addition failed the actions descriptor assertion. Both unmodified pipelines passed. |

The journal and checkpoint checks compare the stored workflow position, lease,
due work, timers, human steps, cancellation key and task events across a refusal.
The original authority checks on new proposals and submissions are unchanged.
The layout mutation is absent from the branch.

**Limit.** As recorded in the review, a manual-compensation mark on an earlier,
already verified action of the same task does not hold closure of the current
verified action. The opening engine behaves the same way. This correction
leaves that rule unchanged.

### Evidence behind the corrections

The [#137 investigation](https://github.com/FBAMBOO/eaief-product/issues/137#issuecomment-8291378977)
covered pinning and termination. Two additional searches covered how to
present an unrecognised object and where to reject an incomplete history.

* Kubernetes [apimachinery, f063842](https://github.com/kubernetes/apimachinery/blob/f063842c6ab9ac1e4c4cc55a48cfc4daa74407c9/pkg/runtime/serializer/json/json.go#L160-L165)
  preserves the original bytes when decoding into an unknown object. Its
  [tests](https://github.com/kubernetes/apimachinery/blob/f063842c6ab9ac1e4c4cc55a48cfc4daa74407c9/pkg/runtime/serializer/json/json_test.go#L495-L526)
  cover empty and populated objects. This separates access to stored data from
  interpretation. It cannot establish that a workflow is safe to close.
* Temporal [22c7b92](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/common/persistence/versionhistory/version_history.go#L230-L249)
  resolves the version covering a specific event. Its
  [tests](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/common/persistence/versionhistory/version_history_test.go#L413-L460)
  span multiple versions and reject out-of-range IDs. EAIEF has an exact
  revision reference and must also bind the plan to the task.
* Temporal's [backfill check](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/ndc/workflow_state_replicator.go#L2155-L2183)
  tests each event against its expected position and version before advancing.
  The [tests](https://github.com/temporalio/temporal/blob/22c7b922eb321415ad54ddabd67d7ec4d19c3b53/service/history/ndc/workflow_state_replicator_test.go#L477-L514)
  include an early end, a gap and a wrong version. EAIEF cannot fetch missing
  events from another cluster. It holds the request and checks the receipt
  separately. The layout guard uses the built engine as its independent source
  for the stage sequence. An internally consistent descriptor alone cannot
  establish agreement with a new engine.

## Registry failures and bounded recovery (ruling 340)

### PostgreSQL setup (#154)

A registry error before pytest should permit a later successful pull of
the selected image while keeping exhausted setup failures distinct from
test failures. In [224.1](https://github.com/FBAMBOO/eaief-product/actions/runs/53212216363/attempts/1)
the PostgreSQL 14 / Python 3.15 reversals pull got HTTP 502 during registry
authorization. In [225.1](https://github.com/FBAMBOO/eaief-product/actions/runs/53230050491/attempts/1)
the 19 / 3.11 limits pull got HTTP 502 fetching a blob. Both exited on
attempt one. Neither ran pytest. In each run the affected evidence job
named its missing report (`postgres-workflow-reversals.xml` or
`postgres-workflow-limits.xml`). All four reported
`upstream test matrix did not succeed`. The three with complete reports
gave no further cause. Suggested wording for the shared delivery step is
"Upstream matrix failed. Check producer setup, pytest and upload steps
across all cells." The step runs before `tools/check_postgres_run.py`, so
changing the checker cannot clarify this failure. Left the step unchanged.

Two parallel searches covered the pull and the job result separately.

* [actions/runner 55f52e5, container setup](https://github.com/actions/runner/blob/55f52e57985ab40b2bce0e5747564787525abaae/src/Runner.Worker/ContainerOperationProvider.cs#L198-L226)
  stops at success, backs off between failures and throws after three.
  Its [health checks](https://github.com/actions/runner/blob/55f52e57985ab40b2bce0e5747564787525abaae/src/Test/L0/Worker/ContainerOperationProviderL0.cs#L35-L100)
  cover healthy and failed startup. They do not exercise this shell loop.
  The runner handles managed containers with jitter. Our explicit pull
  needs its own retry with the prescribed 15 s and 30 s pauses.
* [actions/runner 55f52e5, step outcomes](https://github.com/actions/runner/blob/55f52e57985ab40b2bce0e5747564787525abaae/src/Runner.Worker/StepsRunner.cs#L231-L280)
  propagates a failed step into job status. The
  [condition tests](https://github.com/actions/runner/blob/55f52e57985ab40b2bce0e5747564787525abaae/src/Test/L0/Worker/StepsRunnerL0.cs#L145-L174)
  show the next success-dependent step is skipped while diagnostic steps
  can still run. Keep a separate named pull with a failing exit. Matrix
  dependency status alone cannot locate a producer or classify its failure.

Ran the extracted step under Bash with stand-ins recording Docker and
sleep calls for all three fixture images. With two initial failures, the
old step failed immediately and the new step logged three attempts and
passed. Three failures exhausted the retries and exited 1. Immediate
success took one pull and no pause. Removing retry, either image tag or
final failure, or changing the delay broke the contract guard. This tests
the actual shell and arguments without timing a registry outage.

### Recovery continuation (#148)

On SQLite and PostgreSQL 19, two foreign received runs tied at the front
of a two-slot page kept a runnable third run out. Both sweeps returned
the same two conflicts. The third should advance on sweep two. The
original `due(now, limit)` always returned the first page. Refusals leave
its keys intact. Dropping the saved position in a throwaway copy of the
repair reproduced both failures.

The two [design searches](https://github.com/FBAMBOO/eaief-product/issues/148#issuecomment-8293126977)
cover reaching later work and retaining a refusal. The code and tests at
oban-bg/oban `6f92030` order claims and reschedule failures, which requires
write authority. temporalio/temporal `22c7b92` separates iteration from
capacity. Here even a refusal costs a slot. hibiken/asynq `b40eda4`
separates archived failures for inspection, but expiry or removal would
lose live work. dbos-inc/dbos-transact-py `d4418f4` preserves the version
binding, which alone cannot make the next row reachable.
For the fixed upper bound, [rails/rails 2d46958](https://github.com/rails/rails/blob/2d469586333a0d31f9dcf5392c3a08cb3be29ee2/activerecord/lib/active_record/relation/batches.rb#L348-L378)
applies an inclusive finish and uses row comparisons on like-ordered
columns. Its [composite cursor cases](https://github.com/rails/rails/blob/2d469586333a0d31f9dcf5392c3a08cb3be29ee2/activerecord/test/cases/batches_test.rb#L1442-L1451)
check both endpoints. A mutable due time still needs the original key,
an exclusive restart and a later traversal for arrivals behind it.

The local engine requires an ordered reader at construction. It remembers
the last attempted pair and initial upper pair per tenant. An AnyIO lock
serializes ticks on that engine, including rotation. The read transaction
ends before claims. Failed discovery preserves the position. A vanished
suffix permits one fresh read before any attempt. A short page or reaching
the upper pair ends a traversal. Each full visit passes at least its
quota of stable keys, even if every claim fails. This gives the bounds in
[the guide](../user/tasks.md#recovering-past-held-runs). The position is
lost on reconstruction (#150). No new scheduling writes or options.

On both stores the third run advanced alone on sweep two, both holds
returned on wrap and the opening engine processed them in order.
The first direct tick kept work rows, leases, timers and revisions intact
and added three policy decisions and three audit entries for discovery
and two attempts. A repeated per-run policy denial also yielded to later
work. Tests exercise ties, moving and missing keys, a failed read,
interruption, overlapping service calls, a one-slot remainder and restart.
The real upper, front and continuation queries used `ix_workflow_due`
on both stores. PostgreSQL included the lower and upper row comparisons
in the index condition. Both embedded pipeline digests and the exported
schema and event catalogue match `4fd7b05`.

**Operator finding, unchanged.** On the base and the repair, the internal
tick held a foreign run with `storage-conflict`. The serving loop discarded
the result. The default telemetry recorded intake but emitted no run log
or stage span for that refusal. The audit recorded a permit for
`workflow.acquire`, with no outcome for the conflict. Checkpoints stayed
unchanged. Direct recovery returned the failure. Operator reporting
remains a separate decision.

## Recovery and proof job corrections (ruling 343)

The [review of the first head](https://github.com/FBAMBOO/eaief-product/pull/158#issuecomment-8301142287)
also found one remaining single pull in the PostgreSQL 19 proof job.
The [setup investigation](#postgresql-setup-154) applies here too. A
stand-in that failed twice stopped the original step on its first call.
The proof job now uses the same three attempts and 15 s and 30 s pauses
as the parts. The extracted step succeeded on the third call, failed
after three failures and needed no pause on immediate success. The
shared guard checks image selection, order, retry and final failure.

### Overlapping callers

With the sweep lock removed, the test should catch two callers reading
the same page. The reviewer saw only three failures in eight trials on
SQLite and none in seven on PostgreSQL. The first claim could proceed
while the second caller still swept the ledger. Hold the first claim
until the second caller queues on the lock or finishes discovery, with
a four-second limit. The unlocked copy repeats an attempt. With the
lock, serving and direct recovery cover two ordered traversals with
each held run reported once per traversal.

### Older stores

A store that declared indexing and renewal but lacked
`supports_due_pages` should have received the ordered-page diagnostic.
It failed the expanded protocol check first and got the renewal
diagnostic. Removing a method from an already recognised store class
can miss this because the runtime protocol caches matches. Check the
original declaration before requiring the expanded protocol and a
callable, positive page declaration. A separate legacy type now gets
the exact page message. Declining the original capability still gets
the renewal message. Both SQL stores bind with the original options.

### Re-entering a running sweep

A stage that starts recovery on its own engine must get an immediate
refusal without moving the cursor or blocking other entries. The lock
raised `RuntimeError` in the same task and a child could wait until the
stage deadline. Removing the refusal reproduced the lock error and the
child exceeded the test's two-second limit on both stores.

The earlier ordered-page research covers traversal. Two further searches
covered the call before it can wait and the error returned to its caller.

* At entry, [django/asgiref 7f37589](https://github.com/django/asgiref/blob/7f375898586148cb964d10fc38a1e3c78815c23c/asgiref/sync.py#L540-L577)
  checks inherited context before submitting work to a single thread.
  Its [exception test](https://github.com/django/asgiref/blob/7f375898586148cb964d10fc38a1e3c78815c23c/tests/test_sync.py#L1117-L1135)
  checks that the guard resets after a failure. A copied boolean alone
  could exclude a child after its parent finishes. Give each sweep a
  fresh marker and compare the caller's inherited markers with the one
  currently live on this engine. Clear it in `finally`.
* At refusal, [python/cpython 08b46cf](https://github.com/python/cpython/blob/08b46cf9675c58f125f8347a25f0b4d441154705/Lib/asyncio/base_events.py#L671-L676)
  checks for an already running loop before entering it. Its
  [nested-loop test](https://github.com/python/cpython/blob/08b46cf9675c58f125f8347a25f0b4d441154705/Lib/test/test_asyncio/test_base_events.py#L2569-L2581)
  asserts an explicit exception. Loop-wide rejection would also exclude
  independent callers. Use the existing `ConfigurationError`, as for
  calling `Engine.sync` inside an event loop. This host usage error has
  no retry flag. A generic runtime exception would record `internal-error`.

On both stores, a handled refusal leaves the lock and position intact.
The outer sweep finishes its page, an independent caller waits its turn
and a child can recover after the sweep ends. An unhandled refusal during
preparation in the enriching state fails the run with
`invalid-configuration` without scheduling a retry. The next run completes.

### Short final page

After the upper row disappears, a short page must end the traversal.
Removing that condition used to pass because the next empty read also
wraps. With a page size of two, attempt runs 0 and 1, delete upper row 3,
then attempt 2 alone. Move 0 between 2 and the old upper key. Both stores
now demonstrate the intended order of subsequent attempts, `[1, 2]` then
`[0]`. Removing the short-page check makes the old suffix yield 0 first.
The engine still leaves unused slots at the end of a traversal. Refilling
from the front remains a separate question under #150.

## Foreign analysis read cost (#153, rulings 345 and 346)

A replacement engine needs the evidence for one validating run. With one
execution, receipt, approval request and vote per unrelated action, reading
1, 25 and 100 such actions took 105, 225 and 600 statements on SQLite.
Cancellation took 264, 504 and 1,254. PostgreSQL 19 gave 102, 222 and 597
for the read and 256, 496 and 1,246 for cancellation. The result was correct.
The reader loaded a plan for each execution, request and vote, and an exact
execution and its plan for each receipt. Cancellation repeated the work
inside the writer.

### Why the lists stay

On each store a revoked approval before dispatch left a request and three
votes with no execution and no child of the plan. The settled control had
the same request and vote counts, one execution child and one receipt.
The plan slot leads to a specific revision. The approval writer starts at
a known intent. No slot enumerates all its intents from a plan, and an
unresolvable plan must still prevent a proof. Ruling 346 keeps the four
lists. Task-only enumeration, backfill and a completeness check belong
to [#161](https://github.com/FBAMBOO/eaief-product/issues/161). The single
execution list on the action refusal path and both reads of cancellation
remain in place.

### Failure and containment research

* Django 5.2 [Exists](https://github.com/django/django/blob/5.2/django/db/models/expressions.py#L1765-L1782)
  and [its tests](https://github.com/django/django/blob/5.2/tests/expressions/tests.py#L601-L619)
  can correlate a negative lookup on an authoritative owner column. The
  approval binding here is inside the wire record. The client-go 1bb406b
  source and tests above for #137 distinguish empty from known complete.
  A queue's initial population test cannot supply a missing ownership edge.
* Django 5.2 [in_bulk](https://github.com/django/django/blob/5.2/django/db/models/query.py#L1148-L1168)
  and [its tests](https://github.com/django/django/blob/5.2/tests/lookup/tests.py#L176-L219)
  split a unique-key lookup at the parameter limit and compare it with a
  complete mapping. SQLAlchemy rel_2_0_36
  [SelectInLoader](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_36/lib/sqlalchemy/orm/strategies.py#L3356-L3382)
  and [its chunk test](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_36/test/orm/test_selectin_relations.py#L2382-L2411)
  illustrate grouping by key and retaining a final partial group.
  Neither treatment of an absent value preserves this reader's ordered
  errors by itself. An absent hit here means the original read is still due.

### Ordered reads

The optional `BulkReader` uses the existing tenant and model predicate,
the same reference check and the same row decoder as `get`. A batch uses
up to 100 identifier and revision pairs, at most 202 bound values. Missing
or unreadable revisions are omitted so an earlier matching execution can
still be returned. The reader verifies kind, identity, tenant and revision
before using a hit. It calls `get` at the original position for every miss.
It only prefetches the next list after the preceding loop finishes.

`test_foreign_analysis_statement_count` checks equal counts through 100,
then one additional query per group at 101, twice on cancellation. Its
repository without the optional method still adds five and ten statements
per additional action and gives identical views and cancellation replies.
Only the test's cancellation writer rolls back to reuse the same run.

The upgrade rows compare the entire decision with the reader frozen at
`3121052` in `tests/oracles/settlement.py`. Separate histories compare
the raw ordered result and the delivered settlement. They cover each
record kind, superseded plans, older executions, a missing plan on either
side of a match and a later unreadable revision. The injected unresolvable
ballot still blocks cancellation. The storage checks compare exact revisions,
duplicates, empty input, multiple chunks, visibility and decoding failures.

| Fault | Failing test on each store | Failed | Passed |
|---|---|---:|---:|
| Return another revision | `test_bulk_reader_matches_exact_revisions` | 2 | 0 |
| Return another tenant | `test_bulk_reader_matches_exact_revisions` | 2 | 0 |
| Bypass the kind and tenant filter | `test_bulk_reader_matches_exact_revisions` | 2 | 0 |
| Replace fallback with map indexing | `test_analysis_matches_ordered_reader_on_altered_histories` | 2 | 0 |
| Accept mismatched identities | `test_analysis_matches_ordered_reader_on_altered_histories` | 2 | 0 |
| Omit every hit | `test_foreign_analysis_statement_count` | 2 | 18 |

### Measurement

Single readings in milliseconds (statement count), before → after, with
one execution, receipt and request per other action, as in the original
measurement. These samples omit votes. Each sample reads the same validating
run on both engines before a real cancellation. The counts include all
statements seen by the database driver. The timings are observations only.

| Store | Others | Opening read | Foreign read | Foreign cancel |
|---|---:|---:|---:|---:|
| SQLite | 1 | 71.4 (56) → 72.4 (56) | 133.9 (104) → 141.8 (104) | 371.2 (262) → 363.5 (262) |
| SQLite | 100 | 74.7 (56) → 65.0 (56) | 675.0 (500) → 273.8 (104) | 1451.1 (1054) → 600.5 (262) |
| SQLite | 600 | 70.8 (56) → 84.0 (56) | 3531.6 (2500) → 978.1 (124) | 7444.9 (5054) → 1990.7 (302) |
| PostgreSQL 19 | 1 | 70.3 (53) → 66.1 (53) | 134.1 (101) → 136.3 (101) | 341.4 (254) → 320.6 (254) |
| PostgreSQL 19 | 100 | 82.6 (53) → 73.9 (53) | 740.2 (497) → 312.4 (101) | 1660.2 (1046) → 662.4 (254) |
| PostgreSQL 19 | 600 | 68.8 (53) → 64.5 (53) | 4043.7 (2497) → 1411.5 (121) | 7844.5 (5046) → 3149.1 (294) |

The number of records read and decoded still grows with the tenant.

## Foreign analysis review corrections (#153, ruling 347)

The [independent review of 9b51042](https://github.com/FBAMBOO/eaief-product/pull/162#issuecomment-8306386794)
found four gaps. The checks below use English synthetic records on Linux,
SQLite and PostgreSQL 19. The PostgreSQL 14 figures come from that review.

### 1. A later damaged row masked a match

Converting `0001-01-01T00:00:00+23:00` to UTC crosses the start of year 1.
A plan or an execution with that stored date raised `OverflowError` during
prefetch. Both stores lost the earlier match even though the original
reader never reached the bad key. Catching only `StorageIntegrity` missed it.

The synchronous call to `decode` now treats a decoding exception during
prefetch as a failed row check. The batch omits that key. Single reads
re-raise the original exception. Only the model decode is inside the new
catch. The batch query and the asynchronous lookup of a payload definition
stay outside it. Injecting a deadline, cancellation, connection loss or SQL
failure during the registry lookup still failed the operation on both
stores. The error type for damaged single reads belongs to
[#163](https://github.com/FBAMBOO/eaief-product/issues/163).

`test_analysis_matches_ordered_reader_on_altered_histories` inserts the
damaged wire bytes directly. For executions it keeps valid heads so that
only a receipt reaches the damaged older revision. On both stores the raw
batch omitted each bad row. Both the ordered analysis and the delivered
settlement matched the frozen reader, including error arguments.

| Damaged record | Match first | Damage first |
|---|---|---|
| Plan named by an execution | Same pending execution | `OverflowError` |
| Older execution named by a receipt | Empty settlement, no proof | `OverflowError` |

Narrowing the catch to `StorageIntegrity` again failed the history test on
both stores. Valid records still used the batches, as the counts below show.

### 3. A later revision outside the SQL range

The review removed the upper bound and all 16 selected cases still passed.
A match before a plan reference to revision 2,147,483,648 must return the
pending execution. With the guard removed, PostgreSQL rejected the int32
argument before the loop and the new history failed with `StorageError`.
SQLite accepted the argument and the history passed. Keeping the guard
defers that key to the ordered read. Both stores returned the earlier match.

### 4. The portable kit missed two invalid hits

The store kit used a duplicate valid key but omitted two negative controls.
Both a reader substituting the latest record for a missing revision and a
reader ignoring the reference kind passed the original kit on both stores.
`check_storage` now requests the next revision beside the valid one and
looks up the same identifier under another kind. Neither key may appear.
`test_store_conformance` rejected each faulty reader on both stores. The
ordinary stores passed. A reader may still omit a valid hit for a single
read to resolve.

### 2. The key range selected by PostgreSQL

A batch should find its keys directly. Without current statistics the
planner sometimes used only tenant and model in the index condition and
filtered the remaining rows for every batch. The returned keys were right.
The [reviewer's SQL timings](https://github.com/FBAMBOO/eaief-product/pull/162#issuecomment-8306386794)
below were taken during parallel work. The single-read column extrapolates
from 1,000 reads.

| Plans | Store and statistics | Batch (s) | Single reads (s) |
|---:|---|---:|---:|
| 1,000 | Both PostgreSQL versions, absent or stale | 0.10–0.14 | 0.9–1.1 |
| 10,000 | PostgreSQL 14, absent | 8.4 | 10.4 |
| 10,000 | PostgreSQL 14, stale | 5.8 | 10.9 |
| 10,000 | PostgreSQL 19, absent | 10.7 | 9.2 |
| 10,000 | PostgreSQL 19, stale | 0.6 | 9.3 |

The single trial added `identifier IN (…)` alongside the exact pairs. These
are SQL times including row retrieval, excluding model decoding. Each table
had one execution per plan. For stale statistics, twelve other tenants
were loaded and analysed before this tenant. Times are medians of three
alternating samples per form at 1,000 and one reading per form at 10,000.

| Store | Plans | Statistics | Pairs (ms) | With identifier filter (ms) |
|---|---:|---|---:|---:|
| SQLite | 1,000 | Absent | 22.4 | 26.5 |
| SQLite | 1,000 | Current | 24.0 | 26.6 |
| SQLite | 10,000 | Absent | 294.1 | 299.2 |
| SQLite | 10,000 | Current | 294.4 | 298.0 |
| PostgreSQL 19 | 1,000 | Absent | 102.3 | 40.2 |
| PostgreSQL 19 | 1,000 | Stale | 66.1 | 84.8 |
| PostgreSQL 19 | 1,000 | Current | 66.8 | 84.3 |
| PostgreSQL 19 | 10,000 | Absent | 7,286.3 | 425.4 |
| PostgreSQL 19 | 10,000 | Current | 645.5 | 428.0 |

Each form returned all expected keys in 10 or 100 statements. SQLite
searched the primary key through revision without statistics and through
identifier with statistics. At 10,000 plans without statistics PostgreSQL
used a generic plan for 95 of 100 queries per form. The extra filter
helped there but slowed the smaller SQLite and analysed PostgreSQL cases.
That ruled it out. The SQL stays unchanged. The persistence guide describes
refreshing statistics after a large load. Limiting the rows by task remains
[#161](https://github.com/FBAMBOO/eaief-product/issues/161).

### Statement test cost

The single-read control repeated the same growth check at 100 and 101
other actions. The two smaller sizes already prove the increase and
compare the complete read and cancellation results. Keep the batch checks
at all four sizes. With votes included, driver counts for read / cancel were
105 / 264 on SQLite and 102 / 256 on PostgreSQL through 100. At 101 they
rose to 110 / 274 and 107 / 266. With single reads at 25 they were
225 / 504 and 222 / 496. The checks retain the step at the chunk boundary
without a timing assertion.

### Research for the corrections

* CPython v3.13.1 [UTC conversion](https://github.com/python/cpython/blob/v3.13.1/Lib/_pydatetime.py#L2004-L2026)
  subtracts the offset. Its [boundary cases](https://github.com/python/cpython/blob/v3.13.1/Lib/test/datetimetester.py#L4993-L5007)
  exercise UTC tuple conversion at both year limits. This explains the
  exception but does not decide when a reader should see it.
  requests-cache v1.2.1 [isolates deserialization](https://github.com/requests-cache/requests-cache/blob/v1.2.1/requests_cache/backends/base.py#L345-L367)
  and [tests enumeration past a bad entry](https://github.com/requests-cache/requests-cache/blob/v1.2.1/tests/unit/test_base_cache.py#L342-L350).
  A fixed list of exceptions and treating an omitted value as absent
  would both be insufficient here.
* Django 5.2 [integer lookups](https://github.com/django/django/blob/5.2/django/db/models/lookups.py#L461-L476)
  and [maximum plus one tests](https://github.com/django/django/blob/5.2/tests/model_fields/test_integerfield.py#L119-L134)
  avoid binding values outside a backend's range. Here that only permits
  deferring a key. Its [cache lookup](https://github.com/django/django/blob/5.2/django/core/cache/backends/base.py#L194-L208)
  and tests for [mixed hits](https://github.com/django/django/blob/5.2/tests/cache/tests.py#L365-L374)
  and [other versions](https://github.com/django/django/blob/5.2/tests/cache/tests.py#L941-L955)
  check omitted keys. The kit must also vary kind independently of ID.
* PostgreSQL REL_17_2 [index matching](https://github.com/postgres/postgres/blob/REL_17_2/src/backend/optimizer/path/indxpath.c#L2618-L2674)
  can use an array predicate on an index column. Its [index tests](https://github.com/postgres/postgres/blob/REL_17_2/src/test/regress/sql/create_index.sql#L837-L848)
  explain scalar and row predicates. [ANALYZE](https://github.com/postgres/postgres/blob/REL_17_2/src/backend/commands/analyze.c#L587-L602)
  updates statistics for the planner, as exercised by the
  [statistics tests](https://github.com/postgres/postgres/blob/REL_17_2/src/test/regress/sql/stats_ext.sql#L85-L101).
  Neither guarantees a particular plan on PostgreSQL 19. The trial used
  its default settings.
* The Django and SQLAlchemy batching tests cited above cover full and
  partial groups. They motivate retaining the statement boundary but
  cannot establish equality of cancellation results. That still requires
  a store without the optional capability in the test.

## Recovery reports before a lease (#159, ruling 350)

### Failure and control

At `b2babbe`, serve a due run created with a different pipeline on a worker
whose coordinator may acquire it. The operator needs to know which claim
failed and why. The old held-run test on SQLite and PostgreSQL 19 captured
a permit and a `storage-conflict` in the returned tick. The worker returned
`None` on close and said nothing about the run. The checkpoint stayed put.
The permit alone cannot tell the operator which worker needs a compatible
pipeline. The same public code can arise after a lease has been issued.

**Raw result.** The local adapter now separates acquisition and resume.
It marks only the checked digest mismatch on the original conflict. It
collects the attempted run and reason on the tick, separately from the
unchanged processed and failed sequences. A failed budget pass or discovery
has a tenant and problem code but no run. This data belongs to the individual
result so overlapping callers cannot take one another's observations.

**Delivered result.** On both stores the served hold produces one
`eaief.workflow.acquire.refused` point with the run and `incompatible-pipeline`.
Direct recovery produces the same point and keeps the original failure.
The audit still has the three permits and the chain also has the budget
commit. No checkpoint moves. A compatible worker advances the same run
one checkpoint in silence. A denied acquisition keeps its policy code.
Injecting the very same conflict text at resume gives no warning and
injecting it at discovery gives `discover` with zero attempted claims.

### Searches and choice

The [two searches in the design note](https://github.com/FBAMBOO/eaief-product/issues/159#issuecomment-8308915097)
give the pinned sources and tests for classification and containment.

* At acquisition, APScheduler 4.0.0a6 identifies a failure where the job
  is still known. Keep that classification point. Discarding a job there
  would deprive a compatible worker of its turn here. Inferring the reason
  from the public code or exception text also confuses unrelated failures.
* At delivery, the client-go v0.32.0 and zap v1.27.0 filters can suppress
  further reports. A change of tenant or run must remain visible. The
  OpenTelemetry Python v1.38.0 batch processor isolates export errors but
  can leave a worker alive after a timeout. Use the existing operator
  warning and local fallback after the sweep, without a new queue or
  worker. An audit write would add a second writer and a count alone
  would omit the run.
* For the shared cutoff, CPython v3.13.3's
  [timeout implementation](https://github.com/python/cpython/blob/v3.13.3/Lib/asyncio/timeouts.py#L85-L123)
  and [cancellation tests](https://github.com/python/cpython/blob/v3.13.3/Lib/test/test_asyncio/test_timeouts.py#L182-L201)
  distinguish an expired deadline from external cancellation. Pass one
  absolute deadline to the existing bounded export and skip the exporter
  once it expires. A deadline cannot preempt blocking synchronous code.

The recovery tests use two tenants, ordered pages at and over the cap
and an adapter with only the old result. With no exporter or one that
raises, hangs or cancels itself, both local warnings survive. A scripted
clock checks the total delay and a healthy run behind a hold advances on
the next sweep. The [ruling](https://github.com/FBAMBOO/eaief-product/issues/159#issuecomment-8309015277)
keeps live traversal and rotation unchanged. Restart continuity and
refill belong to #150 and a durable mark to #164.
