# Action refusal matrix under ruling 187

The case ID suffix below follows the backend name. Each test ran with both `asyncio-sqlite` and `asyncio-postgres` under PostgreSQL 19. The c3 trial selected both c1 and c2. The other mutations selected one pair each. Each change was confined to a copy of the source and reversed byte for byte.

| Row | Isolated fault | Catching test under `tests/integration` | Raw failures SQLite / PG | Delivered control after restoration |
|---|---|---|---:|---|
| a | Bypass the entire workflow fence in execute | `test_workflow_actions.py::test_action_refusal_at_publication[…-before]` | 1 / 1 | Withdraw the ballot before publication. No execution, one refused audit, no call. The approved request executes once. |
| b | Skip the broker recheck after queue publication | `test_workflow_actions.py::test_action_refusal_at_publication[…-withdraw]` | 1 / 1 | Withdraw the ballot after queueing. Cancel the queued revision before submit. An unchanged ballot reaches submission. |
| c1 | Remove the revision limit after ballot expiry | `test_workflow_actions.py::test_action_at_the_task_boundary[…-action-expiry]` | 1 / 1 | One expiry opens a second ballot. The second expiry blocks with exactly two calls and two closed steps. |
| c2 | Remove the proposal revision limit | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | The excess proposal is blocked. The admitted revision reaches an open ballot. |
| c3 | Remove both replan limits | `test_workflow_actions.py::test_action_at_the_task_boundary[…-action-expiry]` | 2 / 2 | Both the expiry and proposal tests detect this change. |
| d1 | Omit the question creator check in wake | `test_workflow_ballots.py::test_action_ballot_belongs_to_current_request` | 1 / 1 | Another principal cannot wake the ballot. The creator sees pending, then approved. |
| d2 | Omit current position, principal and request head in wake | `test_workflow_ballots.py::test_action_ballot_belongs_to_current_request` | 1 / 1 | A stale pending head fails against an approved vote. The real head wakes the run. |
| e | Ignore the model text digest on replay | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | Exact text replays. One extra space gives a conflict. |
| f | Ignore the validation target and outcome | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | Failed validation creates no request. Passing validation admits the proposal. |
| g | Treat a denied assessment with a risk rank as usable | `test_workflow_actions.py::test_submission_assessment_does_not_queue_or_consume_approval` | 1 / 1 | Deny gives PolicyDenied. A permitted assessment records moderate risk without queueing. |
| h | Ignore action digest and task at RUN-15 to RUN-17 | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | Stale digest stops RUN-15. Restored evidence opens approval. |
| i | Skip check_binding | `test_workflow_ballots.py::test_action_ballot_belongs_to_current_request` | 1 / 1 | A different requester conflicts. The exact pending request matches. |
| j | Ignore action creator and run principal in prepare | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | Each different principal is refused. The original identity reaches approval. |
| k | Ignore changed effective mode in transition | `test_workflow_actions.py::test_action_plan_boundaries` | 1 / 1 | Changed effective mode cannot publish approval. The actual comparison can. |

## Queue withdrawal and expiry under ruling 189.4

At `b1216a9` the original 27 SQLite action and ballot items passed on
the control, with each isolated fault, and after byte-for-byte restoration.
The new cases run through the task facade. The focused controls on SQLite and
PostgreSQL 19 passed all eight items before and after the trials. Within each
trial the approved action still completed once on each store.

| Row | Trigger and isolated fault | Catching case in `test_action_refusal_at_publication` | Observed under fault · SQLite / PG | Expected and restored behavior |
|---|---|---|---|---|
| m2 | Revoke after queueing and lose confirmation of cancellation. Remove the exception identity check in `ActionSteps.execute`. | `uncertain` | 1 / 1 failed because dispatch did not raise `StorageConflict`. | No RUN-16 checkpoint or call. The task remains executing with the same queued row. Replay cancels that row before submission, then blocks without an effect. |
| m6 | Publish with one second of ballot lifetime left. Advance exactly to expiry before the second check. Remove the engine expiry comparison. | `queue-expiry` | 1 / 1 failed the `cancelled_before_submit` check. | The engine withdraws before entering submission. The refused row and task history are verified, with no external call. The broker's later check alone cannot ensure withdrawal at the earlier boundary. |

## Full-pipeline interruptions under ruling 192

Each trial used a separate copy of the package. On SQLite and PostgreSQL 19
the eight focused items passed before injecting faults and again after
byte-for-byte restoration. During each trial the uninterrupted S4 control
passed on both stores. The test IDs below are in
`tests/integration/test_workflow_interruptions.py`. The execution archive
retains the three patches and the raw logs separately from this table.

| Fault | Trigger and expected result | Catching case | Observation with the fault on each store |
|---|---|---|---|
| Repeat a committed stage | Kill after RUN-03. The new process must enter only RUN-04. | `test_resume_full_pipeline[asyncio-{store}-RUN-01]` | Calling RUN-03 in the new process produced RUN-03 then RUN-04 on the same fence. The invocation trace failed even though the operation was idempotent. |
| Submit twice | Kill after the broker observes submission, before RUN-16 commits. Reconcile with replay disabled. Require one submission and one effect. | `test_recover_after_broker_observed_submission[asyncio-{store}]` | A second submission during reconciliation failed the instrument's submit count. Effect deduplication alone would miss the call. |
| Change the result | Kill after RUN-20. RUN-21 must retain the uninterrupted released result. | `test_resume_full_pipeline[asyncio-{store}-RUN-17]` | A qualified partial result after restart failed the comparison of semantic digests. |

## Settlement and restart under ruling 195

The same 11 controls passed before and after the isolated changes. Each paired
row ran on SQLite and PostgreSQL 19. The two literal trials inspect source once
each. All eight changes were detected. The raw logs and JUnit list the individual
failed items separately from the restored controls.

| Fault | Catching test | Raw result with fault | Restored control |
|---|---|---|---|
| Omit the settling stage's dispatch declaration | `test_compensated_replan_is_atomic` | InvalidValue on both stores instead of the dispatch conflict | Reject forged evidence and commit both edges once on replay. |
| Classify the requested replan as an ordinary transition before validating its shape | `test_undeclared_replan_rolls_back_without_failing_the_task` | Missing InvalidValue twice | The same lease can run the valid step after rollback. |
| Add a stage literal to the driver | `test_stage_names_belong_to_the_configured_pipeline` | Driver path reported | No pipeline name under the driver. |
| Add a stage literal to the storage port | Same literal test | Port path reported | No pipeline name under the ports. |
| Remove the absent-mode check | `test_settled_mismatch_at_limit[…-zero]` | invalid-value twice | Low-level intake fails with policy-denied. The independent governed sibling advances to scoped while the first task remains held. |
| Remove the expiry advance from restart | `test_resume_full_pipeline[…-RUN-01]` | Two stale workers, no next entry | A live contender is refused without a checkpoint. The new process acquires a higher fence after expiry and finishes once. |
| Resubmit a business-completed execution during reconciliation | `test_recover_after_broker_observed_submission` | Two submits and one effect on each store | One submit, one effect, one release. |
| Same resubmission with a target that applies duplicates | Same submission test | Two submits and two effects on each store | With only the target change, both controls also have one submit and one effect. |

## Restart, settlement and stored evidence (196.3 and 197)

The paired trials use SQLite and PostgreSQL 19. The registry trial checks
the route once, independently of storage. The restart controls passed 3/3
on each side. The settlement controls passed 8/8 on each side. The original
B1, B7 and B10 probes had all survived on both stores. To reach the writer
directly, exercise the storage projection separately from the normal broker.
`atomic` below denotes `test_compensated_replan_is_atomic`. `declaration`
denotes `test_dispatch_declaration_binds_the_pipeline`.

| Change in the trial copy | Catching item | Raw result | Control |
|---|---|---|---|
| 196.3.1 Remove the post-kill advance | atomic | Live lease conflict twice at fresh acquire | Refuse a different holder with the snapshot intact, expire and reacquire with a higher fence. |
| 196.3.2 Give RUN-06 a checkpoint in the engine route | test_registry_has_a_stop_for_each_durable_stage | Index 5 now RUN-06 instead of RUN-08 | Derive internal stops from enrichment stages absent from the configured pipeline. Check the independent durable route and the actual driver. |
| B1 Omit the original state check | atomic | Two missing conflicts | Reject a verified original offered as its own reversal. Keep the view and history. |
| B2a Omit original and settlement id equality | atomic | Two missing conflicts | A compensated original and a child reference isolate the id check. Only the original can support this replan. |
| B7 Omit the required block with evidence | atomic | Two missing conflicts | Reject continuation and missing evidence for a compensated original. |
| B7 Same omission after reversing a verified original | test_s4_unresolved_disposition, completed correction | Two missing conflicts | Reject continuation and block with the child evidence. |
| B8 Ignore a bad settlement declaration | declaration | Two missing configuration errors | Reject the misdeclared pipeline. |
| B9 Drop the declaration from the pipeline digest | declaration | Digest collision on both stores | Distinguish declared and undeclared pipelines. |
| B10 Ignore absence of settlement support | test_cancel_undeclared_reconciliation | Missing dispatch twice | End undeclared reconciliation normally. |
| B11 Ignore a nonmatching receipt | atomic | Two missing conflicts | Reject a mismatched comparison. Accept the original verified match. |
| 197.4.1 Omit the length guard in the driver | test_missing_dispatch_outputs_remain_a_conflict | IndexError twice | Cancel reports a conflict with no change to the task or run. |

| 197.4.2 Disable the common minimum count | test_stage_reader_requires_its_evidence and test_missing_dispatch_outputs_remain_a_conflict | 16 missing conflicts. The two drives log IndexError and report the driver's later conflict. | All eight consumer cases reject empty and one-short checkpoints, accept the minimum and allow a valid action through. |

The verified parent with a verified compensating child is also tested
directly in the atomic case. With both checks enabled the parent's state
decides first. For a separate experiment use only that pair, omit the
parent state check and keep the id comparison. Both cases still refuse.
Removing the id comparison as well loses the conflict on both stores.
The additional compensated-parent case catches the id mutation alone.

The paired count tests use a matching index entry in every trial. The
unchanged positive dispatch is `test_action_at_the_task_boundary` with
`action-unconditional`. See the [shape scan](wp-13-investigations.md#truncated-checkpoint-outputs-1974)
for the full reader inventory.

## Binding the proposal to the dispatch (198)

Each row is an isolated fault on SQLite and PostgreSQL 19. The stored-row
item is `test_only_this_rounds_action_can_settle`. The declaration item
is `test_dispatch_declaration_binds_the_pipeline`. The paired two-round
items are `test_replanned_dispatch_belongs_to_the_current_action` with
`previous` and `current`. All rows below fail on both stores. In the
unmodified pipeline the stale cases remain reconciling through resume,
read, cancel and deadline. The control identifies the live second
execution. Neither action is delivered.

| Fault | Catching item | Raw observation with fault | Unchanged control |
|---|---|---|---|
| Omit the intent reference | Stored row | The other intent settled. | Only the current intent settles. |
| Compare plan id without revision | Stored row | The first revision settled. | Verify the exact plan reference. |
| Omit the execution key | Stored row | A different key settled. | The proposed key matches. |
| Omit the proposal task | Stored row | No conflict when resolving a proposal for another task. | The matching task resolves its request. |
| Omit the proposal digest | Stored row | No conflict on the earlier digest. | The saved digest resolves the proposed request. |
| Accept any refused request of this task | Stored row | A prior refusal was accepted. | Only the current refusal yields no execution. |
| Ask the broker before checking the binding | Previous | One broker call instead of zero. | Reject the stale pair before calling. The current case calls once. |
| Resolve proposal iteration zero in the view | Previous | The read did not raise. | Reject a stale pair. The current view reports the second execution. |
| Resolve the first proposal in the driver | Previous | The cancellation did not raise. | Cancellation and deadline both preserve the history. |
| Allow a proposal without settlement | Declaration | No configuration error. | Reject the unpaired declaration. |
| Allow an unprepared proposal | Declaration | No configuration error. | The proposal precedes dispatch and has preparation. |
| Omit the proposal name from the pipeline digest | Declaration | Two different declarations have the same digest. | Distinguish both valid configurations. |

The first service experiment made an extra broker call inside the query
transaction. That changed the failure point on PostgreSQL. The recorded
order trial instead moves the one call ahead of the query on both stores.
The diagnostic output for the extra call is kept separately. A source
selector for the prepared-stage fault initially matched no code. Only the
corrected trial ran that fault.

## Clarification evidence and checkpoint readers (199.4 and 199.6)

Each isolated mutation failed on both SQLite and PostgreSQL 19. The
same 16 unmodified cells passed before and after. The first six rows
use `test_accepted_clarification_requires_its_specification` (in
`test_workflow_authority.py` when these rows were run; moved unchanged to
`test_workflow_clarification_receipts.py` under ruling 204.4). The expected
conflict leaves the question open and all histories unchanged. Valid
answer and genuine expiry controls passed separately on both stores.

| Check removed or weakened | Catching case or test | Raw result with fault | Control |
|---|---|---|---|
| Receipt without pointer | `missing` | Blocked on 1 with an answered question | Conflict, later cancellation succeeds |
| Pointer without receipt | `no-receipt` | AttributeError, task failed instead of rollback | Conflict after question expiry |
| Receipt and pointer fingerprint equality | `unequal` | Enriched on 2 | Conflict |
| Command question | `question` | Enriched on 2 | Conflict |
| Command task | `task` | Enriched on 2 | Conflict |
| Recomputed command fingerprint | `fingerprint` | Enriched on 2 | Conflict |
| Allow fewer than four proposal outputs | `test_only_this_rounds_action_can_settle` | A three-output checkpoint passed with the correct final request | Reject short proposal, accept full proposal |
| Compare only the run id in `_result` | `test_stage_reader_requires_its_evidence[RUN-14-4]` | Revision 2 passed as the run anchor | Reject revision 2, accept revision 1 |

The whole-anchor check applies to every `_result` reader. All eight
reader selections exercised the altered revision in their controls.
Neither the malformed clarification cases nor the isolated checkpoint
reads delivered an answer.

## Review decision evidence (200.3 and 200.4)

Each row is one isolated change to `services/task_review.py`. The case
suffix identifies `test_review_matches_the_recorded_command` in
`tests/integration/test_workflow_authority.py` when these rows were run;
it moved unchanged to `tests/integration/test_workflow_reviews.py` under
ruling 205.3. Both SQLite and PostgreSQL
19 caught every change. The unchanged selection passed all 48 items
before and after these trials. It includes the original release and
withhold controls and the two paths ending the run after a conflict.

| Fault | Case | Raw observation with fault | Restored control |
|---|---|---|---|
| Dereference absent receipt | receipt-lost | AttributeError | Conflict before reading |
| Ignore indexed decision id | receipt-target | Revealed answer | Conflict before reading |
| Ignore receipt fingerprint | fingerprint | Committed withhold | Conflict and rollback |
| Accept changed decision step | step | Committed withhold | Conflict and rollback |
| Accept changed decision delivery | delivery | Withheld against a different target | Conflict and rollback |
| Accept changed decision digest | digest | Committed withhold | Conflict and rollback |
| Accept changed command step | question | Committed withhold | Conflict and rollback |
| Accept changed command task | task | Committed withhold | Conflict and rollback |
| Accept changed command delivery | target | Committed withhold | Conflict and rollback |
| Accept changed command digest | target-digest | Committed withhold | Conflict and rollback |
| Ignore the commanded decision | decision | Released and replay returned release | Both refuse |
| Ignore the commanded reason | reason | Committed withhold | Conflict and rollback |
| Ignore different decision author | author | Committed withhold | Conflict and rollback |
| Ignore eligible principal | eligibility | Committed withhold for another actor | Conflict and rollback |
| Omit adverse material check on resolution | adverse | Committed release | Conflict and rollback |
| Omit replay verification | decision | Replay returned release | Replay conflicts |
| Omit verification at closure | decision | Committed release despite replay conflict | No checkpoint |
| Propagate missing command directly | absent | MissingRecord | StorageConflict |
| Omit verification on read | historical | Revealed answer | Conflict, no raw read |
| Verify only after reading | historical | Conflict after one raw read | Conflict, zero reads |
| Verify before requester check | historical | Conflict for the wrong requester | MissingRecord, zero reads |

The step and command are each compared with the same question and
delivery. The author checks establish equality between the decision,
the command and the eligible principal. This allows each fault to be
tested separately. The evidence archive retains both the original
unmodified results and the failing item ids for each trial.

## Ballot receipt evidence (201.4.2 and 203.2.3)

Each row is one isolated change to `services/task_actions.py`: the six
comparisons of `_check_ballot_receipt` and its two call sites. Every
change was run against both detecting tests on SQLite and PostgreSQL 19
(four items) and was caught on both stores. The unchanged four items
passed before the first change and after the last, and the tree was
clean after every restore. `test_only_an_actual_approval_can_precede_a_revocation`
(`tests/integration/test_workflow_authority.py`) calls the helper
directly, so it cannot see a call site, and with either the reference
or the fingerprint comparison removed the other one still refuses each
of its damaged receipts. The call sites, the
reference and the fingerprint are detected by
`test_action_ballot_belongs_to_current_request`
(`tests/integration/test_workflow_ballots.py`), whose `ballot` exercise in
`tests/workflow/planning_checks.py` damages a stored receipt and expects
a conflict from both `wake` and the stage's `advance`.

| Check removed or weakened | Catching test, both stores | Raw result with fault | Restored control |
|---|---|---|---|
| Same request id (`recorded.id != current.id`) | `test_only_an_actual_approval_can_precede_a_revocation` | DID NOT RAISE StorageConflict for a receipt naming another request (authority.py:998) | Conflict |
| Revision order (`recorded.revision >= current.revision`) | same | DID NOT RAISE for a receipt naming a revision after the head's | Conflict |
| Recorded state (`recorded.state != APPROVED`) | same | DID NOT RAISE for a receipt naming the pending revision | Conflict |
| Reference (`receipt.result != request_ref(recorded)`) | `test_action_ballot_belongs_to_current_request` | `wake` accepted a receipt naming the pending revision with the approved digest (planning_checks.py:172) | Conflict from `wake` and `advance` |
| Fingerprint (`receipt.fingerprint != recorded.digest`) | same | `wake` accepted a receipt with the pending digest (planning_checks.py:172) | Conflict from `wake` and `advance` |
| Absent record (`MissingRecord` raised as `StorageConflict`) | `test_only_an_actual_approval_can_precede_a_revocation` | `MissingRecord: Revision unavailable.` escaped for a receipt naming an absent request (authority.py:999) | StorageConflict |
| Call in `wake` | `test_action_ballot_belongs_to_current_request` | `wake` accepted the damaged receipt (planning_checks.py:172) | Conflict |
| Call in `after_ballot` | same | `advance` accepted the damaged receipt (planning_checks.py:174) | Conflict |

The ordinary histories of 201.4.1 are the positive controls:
`test_recorded_ballot_follows_ordinary_histories` (in
`test_workflow_ballots.py` when these rows were run; moved unchanged to
`test_workflow_ballot_histories.py` under ruling 204.4) gives the same trail
at `35e7390` and with the check on SQLite, PostgreSQL 14 and
PostgreSQL 19. They were not run under the changes above and are not
counted as detecting tests.
