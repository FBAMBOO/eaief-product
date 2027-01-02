# Embedded tasks

Use `from eaief import Engine` in the application that owns the task.
The application names a store, supplies an authenticated request context
and installs the services the task can use. Nothing sends a prompt until
you configure a provider and authorize its destination.

## Open the engine

Follow the [persistence guide](persistence.md) to migrate the store.
Supply the same settings and explicit location throughout. The async
context manager calls your `configure` function with the enforcement
service for that store. Return a `Runtime` from
`eaief.services.task_runtime`. Share the requirements service between
context and enrichment, the ledger between calls and enrichment, and
the enforcement service between the workflow and delivery.

```python
from eaief import Engine


async def submit(settings, location, configure, ctx, create, prompt, envelope, spec, run):
    async with Engine.open(settings, location, configure) as engine:
        operation = await engine.tasks.create(ctx, create, prompt, envelope, spec)
        command = run(operation.task)
        await engine.tasks.run(ctx, command)
        return await engine.tasks.read(ctx, operation.task)
```

Here `run` is your function that builds a `RunTask` for the new task
reference. The caller supplies a `CreateTask` with an idempotency key,
an `OriginalPrompt`, the matching `RequestEnvelope` and a
`TaskSpecification`. Save the key and the returned operation. Reuse a
key only for the same request. If you ask the engine to obtain a
specification from the model, provide its call budget at creation.
Synchronous hosts can use `engine.sync` from outside an event loop.
Inside an event loop, await the operation directly.

Leaving the context manager first stops the workers, within
`close_seconds`, and then closes the store, within 6 seconds. The two
bounds add up. Past the second one it raises `storage-error`. See
[Closing a store](persistence.md#closing-a-store).

Choose a model adapter and workflow manifest from the installed tenant.
Configure the requirements profile, projected destinations, verification
policy, stage label, budget bounds, maximum rounds, reviewer and human
deadlines. Supply a coordinator for each tenant the worker serves.
Coordination uses the service identity. Work on behalf of a requester
uses their current authority and records the coordinator and run.
Revoked authority cannot be restored by replaying an older request.

## Read and continue a task

`tasks.read(ctx, task)` returns the current task, operation, outstanding
step reference, mode decisions and gaps. `operations.read(ctx, ref)`
reads an operation. Both return the same missing-record problem for
someone else's reference as for an absent record. A workflow permit
alone does not give a second principal the creator's view.

| State or observation | Operator action |
|---|---|
| `received`, `scoped`, `enriching` | Inspect intake and the latest requirements report. Keep the original operation reference. |
| `waiting_human` | Read the outstanding question. Submit a clarification through `tasks.clarify` or route a review to the designated independent reviewer. |
| `awaiting_approval` | Send the exact plan and action binding to eligible voters. Submit decisions through the approval service. A resume command carries no vote. |
| `planning`, `executing`, `validating` | Check the current stage, budget and broker records before starting further work. |
| `retry_wait` | Allow the recorded timer to become due. Restarting a worker does not reset the deadline. |
| `blocked` | Inspect the gaps, mode decision and transition reason. Supply missing evidence or resolve the policy or configuration problem before requesting resume. |
| `cancel_requested`, `reconciling` | Inspect the broker's execution and receipt history. Resolve the external effect through the broker before making a replacement plan. Never resubmit an uncertain effect by hand. |
| `completed`, `partial` | Request `tasks.delivered(ctx, task)`. Check the delivery disposition and task outcome before presenting an answer. |
| `failed`, `cancelled`, `archived` | Preserve the operation and audit history. The state alone cannot establish whether an external effect occurred. |

Use `tasks.resume` with a `ResumeTask` after answering a question.
An unanswered live question stays open. Clarification changes the
specification and requires fresh checks. A reviewer uses
`tasks.decide_review`. The requester and coordinator cannot review
their own work. Review cannot release a material unsupported or
contradicted claim. The original answer stays unchanged. An expired
review can leave the task partial with no answer released.

Use `tasks.cancel` with a `CancelTask` for a cancellation request.
For a restart use `tasks.recover()` for one bounded sweep or run
`tasks.serve()` as a managed worker. Sweeps rotate through the configured
tenants within the work limit. A successor needs a valid lease and the same pipeline.
Finish or cancel open tasks before an upgrade that changes the pipeline.
A replacement can read a run opened by a different pipeline, but it cannot
resume it. If the replacement does not recognise the history, the view shows
no pending execution, so ask the version that opened the run for its status.
A resume of a blocked task is refused as a policy denial. Other
resumes meet a storage conflict. When recovery attempts a held run it reports
`storage-conflict` and leaves the run due.

As the requester, use `tasks.cancel` to close a blocked task or a task waiting
for approval. For a task in `executing`, `cancel_requested`, `reconciling` or
`validating`, the replacement checks the opening pipeline's stored history,
even if actions are now disabled. It can close a recognised embedded run when
the broker refused the proposed action before queueing, stopped it before
submission, verified its effect with a matching receipt, or completed a
reversal. It can also close a validation after verified settlement, or an
analysis without action stages or related action records, including a wait for
human review. Cancellation leaves any external effect in place. It neither
submits an action nor releases an answer.

* `Reconcile outstanding execution before ending a task.` means the history
  is recognised but the outcome is unproved. Check `pending_execution` in
  the task view. An authorised operator can investigate the broker journal
  and reconcile where possible. A queued execution, an expired lease or
  an empty lookup on an action path cannot establish settlement.
* `Incompatible pipeline.` on cancellation means the checkpoint history
  is unrecognised. Use the version that opened the run to close a pipeline
  built from your deployment's own stages.

Once the outcome is proved, retry with a fresh cancellation key. An earlier
accepted key still returns its original operation, even if that reply only
recorded a cancellation request.

Choose positive durations in seconds for leases, renewal, stages,
tasks, retries and ticks. Renewal plus the stage duration must be
strictly shorter than the lease. Configure the retry count, tenant
limit and work limit per tick. Check a failed stage's diagnostic code
and audit trail without copying stage content into a log.

### Recovering past held runs

Keep one engine running with `tasks.serve()` or call `tasks.recover()`
repeatedly on that engine. Use the latter to inspect each sweep's result.
A permit for `workflow.acquire` in the audit records permission to try.
The claim can still fail. An engine belongs to one event loop because
releasing the sweep lock does not wake a caller waiting in a second live loop.

With the local workflow, both calls report refusals through the operator
telemetry configured on enforcement. Look for `eaief.workflow.acquire.refused`
in `Telemetry.log`. Each sweep produces one point per affected tenant under
that tenant's coordinator context. All points share the sweep completion
time. The value is the number of refused runs. The attributes are

* `phase` — `acquire` for a claim that failed before a lease was returned,
  or `discover` when the budget sweep or discovery failed for the tenant.
* `count` — the full number of refused runs, equal to the value.
* `refused` — the first 100 pairs of `run` (run ID) and `reason` in attempt
  order. A pipeline mismatch gives `incompatible-pipeline` while the tick
  still gives `storage-conflict`. Other reasons are problem codes. For
  `discover`, count and value are zero and one pair carries a null `run`
  and the problem code.
* `truncated` — true if more than 100 pairs were available.

The warning repeats on every sweep that tries the held run. A failure
after a lease was acquired belongs to resume and produces no such warning.
A workflow adapter without refusal reporting still returns its usual result.

The engine releases the sweep lock before delivery. A hanging exporter
can delay the next sweep by at most one shared `telemetry_seconds` budget
(default one second), assuming it yields to cancellation. If no exporter
is configured, it fails or the budget runs out, look for a warning on
`eaief.telemetry` for each unexported summary. The local logger omits the
request context. Protect the log as it includes run IDs. Delivery is best
effort. Shutdown, dropped logs and the cap can leave gaps. A warning is
neither a durable history nor a change to the run's due time.

A stage must never wait for a sweep on its own engine, however the sweep
started. During recovery, `tasks.recover()` from that stage or a child
that inherits its context raises `ConfigurationError` immediately, even
through another engine. Without that context the call can wait for the
lock until the stage deadline and fail the run with `operation-timeout`.

If a stage without an action lets the refusal escape directly, its run
fails with `invalid-configuration` and the engine does not retry the stage.
If a child in a task group lets it escape, the group wraps the error and
the run fails with `internal-error`. Instruments, connectors and model
adapters must never start recovery on their own engine. An interrupted
action can require reconciliation or manual work.

An independent `tasks.recover()` alongside `tasks.serve()` waits for the
current sweep to finish. A child task can recover normally once its
original sweep ends.

For each tenant, the engine visits due runs in order of due time and then
run ID, up to the last key due when that traversal began. It resumes after
the last attempt. Every attempted claim uses a slot, including a refusal.
Every continuously held run with an unchanged key is attempted and reported
once per traversal. `Tick.failed` reports only failures from the current
sweep. A new earlier key or a key beyond the upper bound waits for the
next traversal.

With one tenant, let P be the smaller of `tick_limit` and `tenant_limit`.
Starting at the front, work behind H held runs gets its turn within
`ceil((H + 1) / P)` sweeps. For example, after a full page of P refusals,
the next runnable run gets its turn on sweep two. With N tenants the
conservative bound is `N × (H + 1)` sweeps because a visit may have only
one slot left. A fixed set of M due runs takes at most `ceil(M / P)`
sweeps for one tenant or `N × M` for several, where M counts that tenant's
runs. These bounds assume completed sweeps, successful discovery, stable
keys and no competing changes. Work that must wait for wrap also needs
time for the remaining part of the current traversal.

When slightly more than P runs are due, the last sweep can leave up to
P − 1 slots unused per traversal (with P = 10, 11 healthy runs of 15 stages
took 30 sweeps versus 23 at `dd9465c`, alternating 10 and 1 attempts for
an average of 5.5 while all 11 were active).

Rebuilding the engine before each sweep resets the position and tenant
rotation. A full page of refusals can then keep later work out indefinitely.
Continuity across restarts is tracked in
[#150](https://github.com/FBAMBOO/eaief-product/issues/150).

### What a resume does with an action that already ran

A blocked task can be resumed after one of its actions ran. The engine
plans again and compares the new plan with the task's earlier executions.

| Earlier execution of the task | Action that needs an approval | Action the policy permits without one |
|---|---|---|
| Compensated, cancelled before submission or failed before submission | Waits for its own approval | Runs |
| Verified, and not compensated | Waits for a new approval; the earlier approval does not carry over | RUN-15 blocks the task |
| Not settled, or its compensation is open | RUN-15 blocks the task | RUN-15 blocks the task |

A block stores a failed validation on the plan. Its detail names the
earlier execution by identifier and revision. The queue write checks
the same rule again. Each such resume spends one planning call.

To let the action run again, compensate the earlier execution through
the broker **before** you resume the task. The resume stores a new plan,
and the broker then refuses to reverse an action of the earlier one. If
RUN-15 has already blocked the task, two ways remain: have the policy
require an approval for the action and resume, or create a new task.

An irreversible action cannot be compensated. A request to do so makes
the broker record that a person has to correct the effect. The engine
does not know whether that has happened, so the task admits no further
action, approved or not. Create a new task to go on.

### When knowledge or evidence is lost under a task

An open task that used a stopped [knowledge item](knowledge.md) is held
until it has been assessed again. The engine does this by itself at the
next stage: it returns to RUN-05 and builds a new package without the
item. If the item only rests on the one that was stopped, the notice pass
has to reach it first. Until then a resumed run is refused at its next
model call, with a storage conflict, and keeps its lease. Wait for the
pass, then resume. That takes at most the pass interval
(`Runtime.notices`, 60 seconds by default) plus the lease.

If a source record of the plan's package is deleted before the action
ran, the task blocks and nothing runs. If the action has already run, it
stays recorded as verified, because a deletion does not undo an external
effect. The task blocks and delivers no result. To reverse the effect,
request a compensation of its own.

In hybrid mode an agent of the host can propose the plan. The engine
then records no package as the basis of that plan, so a deletion of what
the agent read does not stop the action. The approval and the policy
decision still apply. The tool's reply is withheld after such a deletion
all the same, because the run's steps name both the package and the
plan. A plan proposed outside a task run has no package, and its reply
stays readable.
[Issue 112](https://github.com/FBAMBOO/eaief-product/issues/112)

### What a restart repeats

RUN-01 and RUN-02 commit together. If a worker stops during RUN-01,
the store rolls back the prompt, request and run together. Repeat intake
with the same request and idempotency key. After RUN-02 commits, recovery
uses the stored request.

If a worker stops inside the retrieval round before RUN-08 commits,
recovery starts from the last committed checkpoint (RUN-05 on the
first round). The worker recomputes the following steps from stored inputs.

| Step | What the worker repeats |
|---|---|
| RUN-06 | Identify the open evidence gaps. |
| RUN-07 | Derive retrieval plans and their keys. |
| RUN-09 | Read the stored result references. |
| RUN-10 | Resolve those results against the evidence. |

All four share the RUN-08 checkpoint. A completed retrieval and its
recorded charge are reused, so restarting does not repeat either.

### Stage spans

The engine reports one span per executed stage attempt through the
`Telemetry` adapter named by `Runtime.telemetry`. The name is an entry
point in the `eaief.telemetry` group; the default is `logging`. An
unknown name refuses the engine with a configuration error.

| Field | Content |
|---|---|
| `name` | `eaief.stage.RUN-NN`, the stage's registry row |
| `time` | When the attempt started, by the engine clock |
| `value` | The attempt's duration in seconds |
| `attributes` | `task_id`, `run_id`, `stage`, `iteration`, `attempt`, `outcome`, `trace_id` |

`attempt` is the run's stored attempt. `outcome` is `advanced`,
`waiting`, `completed`, `closing` or `cancelled`, or the error class
name (for example `InvalidValue`) when the attempt failed. A span
carries no prompt, specification value, answer, reason or error
message.

RUN-01 and RUN-02 are executed by intake and get their spans after
intake commits; both report the intake's duration. RUN-06, RUN-07,
RUN-09 and RUN-10 run inside RUN-08 and have no span of their own.

A span is an observation of an attempt. The committed record of the
attempt is its `StageCheckpoint`. The engine buffers spans without I/O
and exports them only after the engine call has returned: at the end of
`create`, `run`, `resume` and `recover`, and after each tick of
`serve`. No export runs while a stage prepares or publishes, or inside
a store transaction, so a slow exporter cannot use up a stage's
deadline. The spans of all the stages one call ran leave together, and
if the process is killed before the call returns they are lost
together.

One engine call (or one tick of `serve`) waits for its spans at most
`Runtime.telemetry_seconds` (default 1 second) in total, however many
stages it ran. The bound holds for an exporter that stops when it is
cancelled; an exporter that ignores cancellation can hold the call
longer. An exporter that raises or does not return changes no result,
checkpoint or task history; the spans it did not export are dropped.

A span's `outcome` is what preparation reported. If the publication
that follows is refused, the span still says, for example, `advanced`,
and no checkpoint exists for that attempt.

## Decisions, actions and spend

Control increases from `agent_autonomous` through `hybrid` to
`eaief_controlled`. The engine selects the highest common declared mode
at or below the request and at or above the required minimum. Read the
mode history newest first. A lower supported mode is a recorded
degradation. A request below the floor or an unsupported combination
cannot proceed. If submission risk raises the floor beyond the active
mode, the task blocks before queueing.

For the embedded action path supply `ActionSettings` including the
execution broker, planner destination, validation profile, classification,
scope, minimum for every risk class, outcome on rejection and expiry,
and a replan bound. Controlled planning uses structured model output.
Hybrid planning accepts a proposal from the configured agent. Both go
through plan validation. The planner cannot set its own risk or vote
on its own behalf. A pending ballot creates no queued execution.
When expiry permits replanning, the replacement plan needs fresh
authority. With a blocking policy, an expired or rejected ballot
ends the wait without a submission.

If the proposal fails validation in the planner, the operation reports
`invalid-value` and the task fails with `stage_failure`. The task view
does not include the model's proposal text.

For a blocked submission, compare the RUN-16 checkpoint with the
execution journal. A refused queue request has an audit entry and no
execution. If a queued action loses authority before submission, the
broker records `cancelled_before_submit` on withdrawal or
`failed_pre_submit` at submission. Neither outcome records a tool call.
If withdrawal cannot be confirmed, the task stays at dispatch. Recover
the existing request and check its authority again before proceeding.

At RUN-17, read the task with `Tasks.read`. A nonempty
`TaskView.pending_execution` identifies the execution that holds the run.
Resolve it through the broker by reconciliation, compensation or
manual disposition. An unverified corrective action also holds the run.
While held, a task cannot end or replan. Other runs can progress while
the worker waits for the lease to expire. Once the execution settles,
cancellation applies normally and the first advance applies an overdue
deadline. The checkpoint and audit preserve the settled reference.

When a correction reverses a mismatch, RUN-17 can return to RUN-05
within the replan bound. The new plan requires fresh admission and
any required approval. At the bound the task blocks. Reversing an
already verified effect always blocks, so repeating that action
requires an explicit human decision. Neither reversal releases the
original result.

Use the [budget ledger](budgets.md) to configure applicable limits and
reserve an upper bound before each billable call. Inspect outstanding
holds as well as settled amounts. Never treat a missing observation
as a free call. For diagnosis follow the task revisions, stage
checkpoints, input and output digests, human steps, timers, mode
decisions, budget entries, execution journal and delivery records.
A verified execution and a released answer are separate observations.

## Test a workflow adapter

Publish the factory in the `eaief.workflow` entry point group. Declare
only implemented capabilities. The local driver requires checkpoints,
leases, timers, resume and cancellation, and an options object that
can bind its stage driver. The optional Temporal client delegates to
a separately installed worker. It requires an authorized client and
matching worker responses. It does not supply the local stage driver.

Build an `Example` from `eaief.ports.testing.workflow` with two fresh
tasks, lease acquisition, a restart function, a controllable clock,
stage entry observations, durable timer reads and receipt counts.
Run `await check_behaviour(adapter, example)` from the same module.
The example exercises a timed pause, a named signal and completion.
Its `stranger` is another principal of the same tenant: the kit requires that
its `query` and `signal` on the example's first run, and its `cancel` on the second
run while that run's timer is pending, are refused with nothing changed.
The repository's local and sample adapters can be checked with
`uv run pytest tests/contract/test_workflow_engine.py -k test_public_workflow_kit --cov-fail-under=0`.
Run the full suite separately for the coverage gate.
