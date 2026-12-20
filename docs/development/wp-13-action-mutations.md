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


## 174.53 mutation matrix (3b-2c-2)

Each of the 28 mutations of 174.53 was applied to a copy of `src/eaief`
at `1f76340` (the worktree was never changed) and the selected items were
run on SQLite and on a PostgreSQL 19 server started for the trial. The
unchanged source was run over the union of all detecting tests, with
every parametrized case, before the first trial and after the last:
68 of 68 items passed on both stores each time (`control-before`,
`control-after`). Sites are lines at `1f76340`, where `src` is unchanged
from `984fb12`. Cells give the failed items of the items selected for the
trial; SQLite and PostgreSQL 19 gave the same items and messages in every
trial. A trial counts as detection only when the failure is the
mutation's own effect (read from the message), not an import or setup
error.

| No | Mutation | Change (site) | Detecting test | SQLite | PostgreSQL 19 | Result |
|---|---|---|---|---|---|---|
| 1 | a checkpoint written before the step's work is committed | `adapters/workflow/local.py:751`: m01: barrier('publishing') right after checkpoint(step); m01c: also await unit.commit() before that barrier | `test_workflow_processes.py::test_real_kill_on_each_side_of_publication[publishing]` | m01: 0 of 1; m01c: 1 of 1 | m01: 0 of 1; m01c: 1 of 1 | no observable effect; combined detected |
| 2 | a checkpoint not written | `adapters/workflow/local.py:733`: 'step = await change.save(' -> 'step = (' (checkpoint built but never saved) | `test_workflow_processes.py::test_distinct_processes_execute_each_step_once` | m02: 1 of 1 | m02: 1 of 1 | detected |
| 3 | a completed stage executed again on resume | `adapters/workflow/local.py:615`: rerun self.stages[row.cursor-1].apply(...) before the current stage apply | `test_workflow_processes.py::test_fresh_process_finishes_only_the_suffix[assess]` | m03: 1 of 1 | m03: 1 of 1 | detected |
| 4 | the lease not checked | `ports/storage.py:178`: 'await leases.require(lease)' -> 'return None' | `test_workflow_processes.py::test_superseded_generation_cannot_enter_or_write_a_stage` | m04: 1 of 4 | m04: 1 of 4 | test added |
| 5 | a superseded holder allowed to write | `adapters/storage/coordination.py:182`: compare (resource, holder, expires_at) only and ignore the fence | `test_workflow_processes.py::test_superseded_generation_cannot_enter_or_write_a_stage` | m05b: 1 of 3 | m05b: 1 of 3 | test added |
| 6 | a stage's request identifier changed on resume | `adapters/workflow/local.py:541`: request key also includes lease.fence | `test_workflow_limits.py::test_renewal_requires_the_exact_unexpired_fence_and_rollback_on_loss` | m06: 1 of 1 | m06: 1 of 1 | detected |
| 7 | a tool submitted again after a restart | `services/execution/broker.py:1286`: reconcile() replays (resubmits through tool.submit, phase replay) every recovered non-compensating execution before status/readback, ignoring replay=False | `test_workflow_interruptions.py::test_recover_after_broker_observed_submission` | m07: 1 of 1 | m07: 1 of 1 | detected |
| 8 | an interrupted model call treated as unsent | `services/budget/accounting.py:258`: expire() ignores the budget.model booking (if booked is not None -> if False) and releases the hold as unused | `test_workflow_limits.py::test_expiry_never_reuses_a_booked_send[incomplete,terminal]` | m08: 2 of 3 | m08: 2 of 3 | detected |
| 9 | the reservation skipped | m09 `services/execution/broker.py:576`: _prepare() enters the tool with holds=() instead of budgets.reserve(...); m09b `adapters/models/observations.py:111`: the model input is written without calling reserve_budget | `test_workflow_ballots.py::test_approval_no_longer_suffices_at_broker_entry[budget]` (tool); `test_workflow_recovery.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[supported]` (model, m09b) | m09: 1 of 1; m09b: 1 of 1 | m09: 1 of 1; m09b: 1 of 1 | detected |
| 10 | a reservation left unsettled after a crash | `services/budget/ledger.py:270`: sweep() finds no due reservation (ids = ()), so a hold left by a crashed call stays reserved | `test_workflow_limits.py::test_expiry_never_reuses_a_booked_send[before,terminal]` | m10: 2 of 3 | m10: 2 of 3 | detected |
| 11 | a timer fired twice with two effects | `adapters/workflow/records.py:190`: m11: drop 'or timer.state != "pending"'; m11c: also read the timer from history[-1] (not the exact ref) and keep the run's waiting/timer reference in publish | `test_workflow_engine.py::test_public_workflow_kit[local]`; `test_workflow_recovery.py::test_resume_after_downtime_preserves_step_and_requester` | m11: 0 of 2; m11c: 2 of 2 | m11: 0 of 2; m11c: 2 of 2 | no observable effect; combined detected |
| 12 | a timer lost over a restart | `adapters/workflow/local.py:781`: wake/human timer kept in memory and not saved | `test_workflow_engine.py::test_public_workflow_kit[local]`; `test_workflow_recovery.py::test_resume_after_downtime_preserves_step_and_requester` | m12: 2 of 2 | m12: 2 of 2 | detected |
| 13 | a signal with different content accepted under the same key | `adapters/workflow/local.py:350`: fingerprint digest([run.id, signal.model_dump]) -> digest([run.id]) | `test_workflow_engine.py::test_public_workflow_kit[local]` | m13: 1 of 1 | m13: 1 of 1 | detected |
| 14 | an answer accepted after expiry | m14 `services/task_clarification.py:142`: the open-question check drops its expiry comparison; m14b `services/task_review.py:209`: the same for the open review; m14c `services/approvals/decisions.py:93`: require_unexpired never refuses | `test_workflow_human.py::test_clarification_restarts_with_one_verbatim_answer_or_blocks_on_expiry[True]`; `test_workflow_human.py::test_review_requires_live_raw_access_and_exact_current_escalation[expire]`; `test_approval_decisions.py::test_expiry_is_recorded_before_even_an_exact_vote_replay`; `test_approval_decisions.py::test_vote_crossing_expiry_before_recording_is_refused` | m14: 1 of 2; m14b: 1 of 1; m14c: 2 of 2 | m14: 1 of 2; m14b: 1 of 1; m14c: 2 of 2 | detected |
| 15 | an answer from an ineligible principal | `services/task_clarification.py:135`: answer() no longer refuses a principal other than the run's stored requester (if row.principal != ctx.principal -> if False) | `test_workflow_human.py::test_clarification_restarts_with_one_verbatim_answer_or_blocks_on_expiry[False,True]` | m15: 2 of 2 | m15: 2 of 2 | detected |
| 16 | a review decision for a changed delivery | `services/task_review.py:212`: Reviews._open() omits escalation(...) (current head and unchanged digest of the escalated delivery) | `test_workflow_human.py::test_review_requires_live_raw_access_and_exact_current_escalation[superseded]` | m16: 1 of 2 | m16: 1 of 2 | detected |
| 17 | the gate's assessment changed by a review | `services/task_review.py:308`: Reviews.released returns the gate view with disposition released and delivered_answer=raw_answer | `test_workflow_human.py::test_review_requires_live_raw_access_and_exact_current_escalation[release]` | m17: 1 of 1 | m17: 1 of 1 | detected |
| 18 | the sufficiency gate skipped in hybrid control mode | `services/task_runtime.py:480`: RUN-11 for an effective HYBRID task commits the report as output without applying its decision | `test_workflow_human.py::test_hybrid_applies_both_independent_gates[unassessed]` | m18: 1 of 3 | m18: 1 of 3 | detected |
| 19 | the delivery gate skipped in hybrid control mode | `services/verification/gate.py:86`: releasable = ctx.control_mode == 'hybrid' or (original condition) | `test_workflow_human.py::test_hybrid_applies_both_independent_gates[unsupported]` | m19: 1 of 2 | m19: 1 of 2 | detected |
| 20 | not_evaluated treated as ready | `services/task_runtime.py:484`: RUN-11 blocks only on 'blocked'; not_evaluated continues as ready | `test_workflow_recovery.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[unassessed]`; `test_workflow_human.py::test_hybrid_applies_both_independent_gates[unassessed]` | m20: 2 of 6 | m20: 2 of 6 | detected |
| 21 | a task run below the minimum mode | `services/task_intake.py:77`: select_mode uses lower = 0, ignoring the configured minimum (intake RUN-03, recheck in task_runtime and RUN-15) | `test_workflow_authority.py::test_governed_intake_preserves_original_before_publication[below_minimum]`; `test_workflow_actions.py::test_action_at_the_task_boundary[action-risk]` | m21: 2 of 3 | m21: 2 of 3 | detected |
| 22 | a degradation not recorded | `services/task_intake.py:342`: ModeDecision.reason recorded as 'requested' when the selection was 'degraded' | `test_workflow_authority.py::test_governed_intake_preserves_original_before_publication[degraded]` | m22: 1 of 2 | m22: 1 of 2 | detected |
| 23 | an invalidated package used after resume | `services/task_runtime.py:590`: RUN-13 drops the view.invalidated test after the rebuild, so a still-invalid reopened package goes to the model call | `test_workflow_recovery.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[still-invalid]` | m23: 1 of 4 | m23: 1 of 4 | detected |
| 24 | a revoked principal's task continued | `adapters/workflow/local.py:577`: on PolicyDenied for the requester the stop step runs the stage with failure None (stage continues under the coordinator) | `test_workflow_authority.py::test_requester_is_checked_again_after_suspension[disabled,policy]` | m24: 2 of 2 | m24: 2 of 2 | detected |
| 25 | cancelled reached with an unresolved execution (B10) | `adapters/workflow/local.py:315`: _ending() returns Advance() instead of raising "Reconcile outstanding execution before ending a task." | `test_workflow_limits.py::test_s4_unresolved_disposition[different]` | m25: 1 of 1 | m25: 1 of 1 | detected |
| 26 | an illegal task edge | `adapters/workflow/records.py:121`: m26: remove transition() in Changes.move; m26c: also local.py:626 transition check -> pass and Event validation skips the MACHINES check for StateChange data | `test_workflow_processes.py::test_stage_cannot_take_an_undeclared_task_edge[received-to-enriching]` | m26: 0 of 2; m26c: 1 of 2 | m26: 0 of 2; m26c: 1 of 2 | test added; single change masked, combined detected |
| 27 | a stage event omitted | `adapters/workflow/records.py:153`: remove the outbox append of the transition Event | `test_workflow_processes.py::test_fresh_process_finishes_only_the_suffix[scope]`; `test_workflow_recovery.py::test_resume_after_downtime_preserves_step_and_requester` | m27: 2 of 2 | m27: 2 of 2 | detected |
| 28 | a stage event emitted twice | `adapters/workflow/records.py:153`: after the outbox append, append a second newly built Event with the same source/subject/time/type/data and a new id | `test_workflow_processes.py::test_fresh_process_finishes_only_the_suffix[scope]`; `test_workflow_recovery.py::test_resume_after_downtime_preserves_step_and_requester` | m28: 2 of 2 | m28: 2 of 2 | detected |

Mutations with no observable effect alone, shown from the code:

- **1.** The checkpoint (`local.py:733-751`), the task move (`local.py:705`)
  and the publication (`local.py:792`) are staged in one fenced write
  transaction opened at `local.py:572`, which commits only when it closes.
  A kill after the staged checkpoint loses the checkpoint and the work
  together, so their order inside the transaction cannot be seen. `m01c`
  also commits the checkpoint before the kill point; the kill test then
  finds a checkpoint without its work.
- **11.** With the pending check removed, the timer is still read at its
  exact revision and revised against an expected revision (the storage
  refuses a mismatch), and publication clears the run's timer reference,
  so a second fire finds nothing to fire. `m11c` also reads the latest
  revision and keeps the reference: the public kit reports "A timer was
  lost or applied twice." and the downtime test sees revision 3 where 2
  is expected.
- **26.** Task edges are checked by the stage classifier
  (`local.py:626`), `Changes.move` (`records.py:121`) and event
  validation against the state machines (`model/events.py:146-153`).
  Removing one is masked by the others. `m26c` removes all three: the run
  stays `running` where the test expects `failed` with
  `illegal-transition`.

Tests added for this matrix (`tests/integration/test_workflow_processes.py`, kit part):

- `test_superseded_generation_cannot_enter_or_write_a_stage`: no existing
  test detected 4 or 5. With the lease check skipped, the late-holder test
  and the kit stay green, because the release still checks the lease, and
  the stale holder is refused only after its stage has run. With the fence
  ignored, the existing successors differ by holder or expiry as well. The
  new test releases and re-acquires with the same holder and expiry, so
  only the fence differs; its positive control resumes with the new lease.
- `test_stage_cannot_take_an_undeclared_task_edge` (`received-to-enriching`
  and a `control` case on a declared edge).

Detected through a second check rather than at the changed site:

- **7.** The extra submission is seen by the shared receipt oracle
  (`tests/oracles/actions.py:228` through `tests/workflow/dispatch.py:140`);
  the test's own count of `submit` calls still passes, because the
  simulator logs a resubmission under the phase `replay`.
- **9 (model path, `m09b`).** The missing reservation is found by the
  ledger after the call (`services/budget/ledger.py:364-365`, "The context
  provider did not reserve its budget."), so the model call has already
  been sent when the task fails. The tool path (`m09`) is refused before
  submission.
- **18 and 20.** The task is still blocked without a model call, because
  context selection refuses the report at RUN-12
  (`services/context/selection.py:47`); the tests detect the mutation
  because the block reason `unassessed` is lost.
- **23.** The invalidated package reaches the model call path, where the
  reservation check (`services/context/calls.py:111`) refuses it before
  any send; the test sees `MissingRecord` escape instead of a blocked
  task. The RUN-13 check runs on every entry of the stage; no test
  invalidates a package while the task is interrupted and then resumes it.

Related earlier rows: 3 matches 192 "Repeat a committed stage"; 7 is near
192 "Submit twice" and 195 "Resubmit a business-completed execution";
16 is near 200.3/200.4 "Accept changed decision delivery"; 25 changes the
B10 path at a different check. Raw output for every trial (`change.diff`,
per store `run.log` and `tests.xml`, `result.json`) is kept with the
3b-2c-2 evidence.

## Task view operation (208.5)

Each row is one isolated change to the 208.5 check in `Tasks.read`
(`services/task_runtime.py`). Each change was applied to a copy of
`src/eaief` at `5adc008`. Six items were run on SQLite and on
PostgreSQL 19:
- the five cases of `test_task_view_requires_the_operation_of_its_run`
  (`test_workflow_indexes.py`);
- `test_runtime_entry_points_refuse_foreign_or_unbound_targets`
  (`test_workflow_runtime.py`).

The unchanged source passed 6 of 6 on both stores before the first
change (`control-208-before`) and after the last (`control-208-after`).
Both stores gave the same items and messages.

| Check removed | Catching test, both stores | Raw result with fault | Restored control |
|---|---|---|---|
| Task comparison (`named is None or replace(named, revision=1) != _task(current)` replaced by `False`) | `[foreign-task]` | `read` returned an operation naming another task on this task's run | Conflict from every call |
| Run comparison (`operation.run != record.result` replaced by `False`) | `[no-run]`; the survey test | `read` returned an operation without a run; `run` and `cancel` refused only with "The task has no workflow." | Conflict from every call |

In the trials above, the other comparison still refuses variants (a)
and (b) of 208.5. Those variants are caught only when both comparisons
are removed, which is the red record at `7e2c11d`.

## Accepted answer and its specification (209.4.3, L-1)

Each row is one isolated change to the comparison added to
`close_clarification` (`services/task_clarification.py`), applied to a
copy of the tree at the correction. The whole module
`tests/integration/test_workflow_clarification_receipts.py` (36 items)
was run on SQLite and on PostgreSQL 19. The unchanged source passed 36
of 36 on both stores before the first change and after the last. Both
stores gave the same items and messages.

| Comparison removed | Catching cases of `test_accepted_clarification_uses_the_specification_its_answer_produced`, both stores | Raw result with fault | Restored control |
|---|---|---|---|
| Content digest (`spec.digest != TaskSpecification(**values).digest` replaced by `False`) | `[answer]` (B2), `[content]` (B6) | The resume returns `running`; the task moves to `enriching` on revision 2 | Conflict; nothing moves |
| Command author (`command.created_by != step.run.principal` removed) | `[author]` (B5) | As above | Conflict; nothing moves |
| Specification author (`spec.created_by != step.run.principal` removed) | `[spec-author]` | As above | Conflict; nothing moves |

No other item failed in any trial. The change, log and JUnit file of
each trial are kept with the 3b-2c-3 evidence (`r209/mut/<name>`).

## Run principal on query, signal and cancel (210.4.3, M-1)

Each row removes one comparison, applied to a copy of the tree at the
correction. The selection is `tests/contract/test_workflow_engine.py`
and `test_engine_refuses_another_principal_of_the_tenant` (13 items on
SQLite and PostgreSQL 19). The unchanged source passed 13 of 13 before
the first change and after the last. Both stores gave the same items.

| Comparison removed | Catching items, both stores | Raw result with fault | Restored control |
|---|---|---|---|
| `query` (`pos.run.principal != context.principal` removed) | `test_public_workflow_kit[local]`, `[sample]`; `test_engine_refuses_another_principal_of_the_tenant` | The stranger reads the operation | `PolicyDenied`, nothing changed |
| `signal` (the same comparison removed) | As above | The stranger's signal is accepted | As above |
| `cancel` (the same comparison removed) | As above | The stranger cancels the run | As above |
| Temporal address (`digest([ctx.tenant, ctx.principal, run.id])` without the principal) | `test_temporal_client_addresses_only_the_callers_own_workflow` | The stranger's calls reach the owner's workflow | Another address; `StorageConflict` |

No other item failed in any trial.

In 3b-2c-4 the kit's stranger `cancel` moved to `resumed` on the second
run (execution boundary guard). The `cancel` row was repeated on SQLite
against the kit module only: `test_public_workflow_kit[local]` and
`[sample]` failed (2 failed, 7 passed, 2 skipped); the restored source passed.

## Cancelled and failed endings (210.6.2, L-3)

Trial m27 of the 174.53 matrix (the outbox append of the transition
event removed in `adapters/workflow/records.py`) over the seven
cancelled or failed runs, on SQLite and PostgreSQL 19. Controls passed
14 of 14 before and after. Detected: the embedded `cancelled` case
(now rebuilt by `cancelled_history`) and
`test_settled_mismatch_at_limit[deadline]`, on both stores. Not
detected: the other five runs, on both stores. The per-run table is in
the investigations record, *Cancelled and failed endings under m27*.

## Stage spans and per-stage notices (210.3.7(f), 211.4.5; H-1)

Each row is one exact source replacement in a scratch worktree of the
candidate, run on SQLite and PostgreSQL 19, then restored. Span rows run
`test_stage_spans_and_notice_types_follow_the_registry[041-positive-statement]`,
the restart test and the retry-and-failure test; notice rows run the
registry test for `041-statement` and `action-approved`. The control
(no edit) passed 10 of 10.

| Row | Mutation | Where | Detected (SQLite, PostgreSQL 19) | Failing assertion |
|---|---|---|---|---|
| 1 | emission dropped (RUN-12) | `services/task_spans.py`, `record` | 2 of 3, 2 of 3 | span multiset |
| 2 | emitted twice | `services/task_spans.py`, `record` | 3 of 3, 3 of 3 | span multiset and span order |
| 3 | wrong stage name (RUN-08 named RUN-05) | `services/task_spans.py`, `record` | 1 of 3, 1 of 3 | span name against `STAGES` |
| 4 | constant attempt | `services/task_runtime.py`, `_prepare` | 1 of 3, 1 of 3 | retry span attempt 2 |
| 5 | trace id dropped | `services/task_spans.py`, attributes | 3 of 3, 3 of 3 | attribute key set |
| 6 | flush moved inside the transaction | `services/task_runtime.py`, `_prepare` and the publish callback | 3 of 3, 3 of 3 | no export with a store transaction open |
| 7 | declared notice removed from a row (RUN-19 `validation.completed`) | `engine/stages.py` | 2 of 2, 2 of 2 | RUN-19 surplus `validation.completed` |
| 8 | undeclared notice emitted (`context.invalidated` beside `context.projected`) | `services/context/publication.py` | 2 of 2, 2 of 2 | RUN-12 surplus `context.invalidated` |
| 9 | "always" notice suppressed at its producer (`policy.decided`) | `services/policy/enforcement.py` | 2 of 2, 2 of 2 | intake missing `policy.decided` |
| 10 | branch notice suppressed where its key holds (`context.projected`) | `services/context/publication.py` | 2 of 2, 2 of 2 | RUN-12 missing `context.projected` |

A first version of row 8 emitted `conflict.opened` with a policy
decision as subject; the event model refused it at construction
(`InvalidValue`, wrong subject prefix), so it was an error rather than a
detection and was replaced by the row above.

## Span export after the adapter call (217.4)

Each row is one source replacement in the candidate tree, run with
`-n 2` over the whole `tests/integration/test_workflow_spans.py` (13
tests per store; row e02 over `tests/resilience/test_policy_failure_telemetry.py`
and `test_admin_deadline_diagnostics.py`), on SQLite, PostgreSQL 14 and
PostgreSQL 19, each PostgreSQL run against a fresh server, then
restored. The control (no edit) passed 13 of 13 on each store. The
detected tests were the same on all three stores.

| Row | Mutation | Where | Detected (each store) | Failing assertion |
|---|---|---|---|---|
| f1a | flush put back at the start of `prepare` | `services/task_runtime.py`, `_prepare` | 9 of 13: registry ×7, retry, call budget | export inside the adapter call; one flush per call |
| f1b | flush after the fenced publication, inside the adapter call | `services/task_runtime.py`, around the adapter's `stage` write | 10 of 13: registry ×7, restart, retry, call budget | export inside the adapter call; one flush per call |
| f1c | flush after each stage, outside the adapter call | `services/task_runtime.py`, `run` | 1 of 13: call budget | one flush per call |
| h01 | emission dropped | `services/task_runtime.py`, `_prepare` | 11 of 13 | span multiset |
| h04 | constant attempt | `services/task_runtime.py`, `_prepare` | 1 of 13: retry | retry span attempt 2 |
| h05a | trace replaced | `services/task_runtime.py`, `_prepare` | 8 of 13: registry ×7, restart | one trace per task |
| h08m | flush inside the stage's store transaction | `services/task_runtime.py`, `_drive` | 9 of 13: registry ×7, retry, call budget | no export with a store transaction open |
| h14 | intake replay marked fresh | `services/task_intake.py`, `begin` | 1 of 13: registry `supported` | span multiset |
| f63a | a specification subject in an extra span attribute | `services/task_runtime.py`, `create` | 9 of 13: registry ×7, retry, exporter control | content search (registry, retry); key set (exporter control) |
| f63b | the specification objective in an extra span attribute | `services/task_runtime.py`, `create` | 9 of 13: as f63a | as f63a |
| e02 | caller cancellation swallowed in `bounded_export` | `services/policy/enforcement.py` | 1 of 18: the caller-cancelled test | caller receives `PolicyDenied`, not the cancellation |

Rows h01 to h14 are the Reviewer's diffs of the delta review, applied
unchanged except h08m, whose removal half no longer applies once
`prepare` has no flush. f1c leaves the observer's check green, as it
should: the flush runs after the adapter call has returned.
