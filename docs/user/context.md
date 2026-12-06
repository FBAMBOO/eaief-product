# Context packages

A context package identifies the evidence and task material selected for one task, stage and destination adapter. A package is addressed by an immutable revision. Its `content_digest` identifies the input independently of the projection request or the time it was built.

## Building a package

Construct a `ContextService` from the requirements service and a deployment mapping of registered adapters to `ContextDestination`. Each entry names the policy destination, model, local WP-08 token counter and its version. Supply a token budget on the command or in that entry. `ContextBudget(maximum=None)` explicitly requests an unlimited budget. Counts retain their measurement basis.

Use `await service.project(context, command)` with a `ProjectContext` naming the task, stage and adapter. The service reads the latest published sufficiency report for that task and stage. Review the returned type before using the result.

| Stored decision or condition | Projection outcome |
| --- | --- |
| `ready`, `conditional`, `not_applicable` | Eligible to build with the recorded witnesses, conditions and open gaps |
| `blocked`, `awaiting_input`, `not_evaluated` | A typed block identifying the decision |
| Missing report | A `no_report` block |
| Changed specification or profile, missing hard witness, or an older report without evaluation coordinates | A `stale` block. Evaluate the gate again |
| A readable required segment containing only whitespace or zero characters | An `unrepresentable_text` block pending the contract decision on issue 56 |

Evidence comes from the stored report. Each item records its exact source revision and segment locator, subjects, predicate, registered authority, typed standing and trust marking. Open gaps identify the requirement, subjects and reason. A condition identifies its originating requirement. Conflict groups identify their sides. A specification records whether its origin was the caller, a model, or unknown for an older record.

The checkpoint-one ordering places pinned conflict sides first, followed by other pinned evidence, then other items. Ties use evidence ID, revision and segment locator. Repeating a request redeems its stored result under current access. A fresh request with identical input reuses the existing revision. A changed content address appends a revision with a predecessor. On read, storage verifies the manifest, ordered source text and content address.

The build publishes its egress decision and package in the same transaction. Source verification finishes before the final writer and the writer rechecks the report, source configuration, permissions and evidence. Checkpoint one implements conservative whole-selection budget checks. Plugin strategies, selective budget and classification omissions, context-backed provider calls, the inspector, diffs and deletion-driven erasure are still under development. [WP-10 task card and design](https://github.com/FBAMBOO/eaief-product/issues/56)
