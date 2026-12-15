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
