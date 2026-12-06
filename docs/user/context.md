# Context packages

A context package records the input selected for one task, stage and destination adapter. Its revision identifies a particular stored build. Its `content_digest` identifies the selected content independently of the caller's request ID and build time.

## Building a package

Construct a `ContextService` with the requirements service and a deployment mapping from adapter references to `ContextDestination`. Each destination names its policy resource, model, tokenizer version and local WP-08 `count_tokens` operation. Set a token budget on the destination or in `ProjectContext`. A command budget takes precedence. `ContextBudget(maximum=None)` explicitly permits an unlimited build.

Call `await service.project(context, command)` with the task, stage and adapter. The service reads the latest published sufficiency report for precisely that task and stage.

| Input | Result |
| --- | --- |
| `ready`, `conditional`, `not_applicable` | Eligible report. The package carries its conditions, open gaps and recorded witnesses. |
| `blocked`, `awaiting_input`, `not_evaluated` | A `decision` block naming the stored decision. |
| A new task without an evaluation | A `no_report` block. |
| Changed specification or profile, missing hard witness, or an older report without evaluation coordinates | A `stale` block. Evaluate the gate again. A WP-09 report that predates publication returns a block with no decision. |
| A hard witness with only empty or whitespace-only cited segments | A `blank_text` block naming the gate decision. The gate can currently return `ready` for this case. [Gate follow-up](https://github.com/FBAMBOO/eaief-product/issues/58) |
| A required pin exceeds the destination ceiling, or the egress policy denies the build | A `classification` or `egress` block. The policy service records the denial. |
| No configured or supplied budget, or the mandatory input exceeds the budget | A `budget` block. A measured shortfall has a token count and measurement basis. |
| An unknown input count without a usable estimator, or a failing strategy | An `unknown_count` or `strategy` block. The result contains no partial package. |

A witness with some non-blank cited segments contributes those segments exactly as read. Each blank segment produces an omission with reason `blank`, the evidence revision and its exact locator. An optional all-blank witness produces only those omissions. An optional witness that has gone out of force produces a `not_in_force` omission. The content digest covers omissions as well as items. Source access is checked before disclosing a reason or locator. A supported non-blank string keeps its original bytes, including leading and trailing spaces.

An item records its evidence revision, cited segment, subjects, predicate, authority, standing and trust marking. A gap names the unmet requirement and its subjects. A condition names its originating requirement. Conflict groups identify their sides. A specification records whether its fields came from the caller, a model or an older input with unknown origin.

## Pins, strategies and destination policy

The builder pins the specification's hard constraints, satisfied hard witnesses, conditions, open gaps and all disclosed sides of each conflict. The default `pins-first@1` orders pinned conflict sides, other pinned items, then remaining items. Within each group the strategy key comes first, followed by evidence ID, revision and locator. The default key is empty. Exact duplicates of the same witness revision and locator have one item and a typed omission. The default `whole-segments@1` preserves every retained byte.

Deployments can register deterministic factories in `eaief.context.ordering` and `eaief.context.compression`. Select a name, version and settings on the destination. A compression strategy declares an identity or a bounded prefix. The service verifies the derived text, skips lossy compression for pins and records applied compression on the item. The shipped strategies make no model calls.

The active policy supplies the classification lattice and destination ceiling. An optional item above the ceiling has a classification omission. A pin above it blocks the build. The package keeps the highest classification of the retained items and the permit for its destination. The writer verifies source and authority changes before publishing.

The counter measures the framed items and the final rendered input, including displayed omissions. To fit a budget, the builder removes whole optional items from the end and measures again. With an unknown count, a configured local estimator must supply an `estimated` count and its name. A counter that sends data uses `ContextDestination.remote_counter`: configure `RemoteCount` with its metered dimensions and corresponding bounds. The service checks egress for each send and reserves the declared budget before calling it.

`tokens` gives the labelled input amount. `pins_required` and `pins_retained` count the mandatory disclosures and pinned items. `relevant_tokens` and `cached_tokens` carry the `unknown` label at build time. An identical rebuild keeps the first package revision and its decision reference. The later permit is recorded in the audit trail. A changed content address appends a revision with its predecessor.

## Reading the model input

`eaief-context/1` uses one line per region inside `⟦eaief-context/1⟧` and `⟦/eaief-context⟧`. Each region identifies its kind, trust marking and pin status. It has metadata, a `⟦text⟧` field and an `⟦end⟧` marker. The header carries the specification fields, conditions, gaps and subjects, conflicts, and visible omissions. Source regions carry the citation and typed standing. Source text is marked `untrusted`. A visible omission locator has its own untrusted region, since the path may contain a source-provided field name. A gap subject copied from the task specification keeps its origin marking. Other resolved subject text is marked untrusted. Caller-declared fields are marked `caller`, extracted fields `model-derived`, and legacy fields of unknown origin `untrusted`.

The codec escapes the two frame brackets, the backslash and Unicode categories Cc, Cf, Cs, Zl and Zp. These include control characters, bidirectional and zero-width format characters, unpaired surrogates and line or paragraph separators. Each escaped character becomes a backslash followed by `u{`, its lowercase hexadecimal code point without leading zeroes, and `}`. Other characters remain verbatim. For example, `The label reads 東京 and café.` is visible as written. Only the renderer can emit a frame bracket or physical line break. Look-alike characters remain inside their original region. This addresses the structure of the input. Model responses to textual instructions are evaluated separately.

## Calling a model and reproducing the input

Configure the journalled adapter's `context_inputs` with the context service. Use `BudgetedCalls.complete_context(ctx, budget, provider, adapter, package)` for a metered task call. The provider takes the stored package reference, checks the task, tenant, stage, destination, model, current policy, present source access and invalidation or erasure, then renders the package internally. A new policy revision requires a fresh build even when it still permits this destination and classification.

The reservation rechecks the package before opening the connection. For a metered call, the budget hold, model observation and input record commit together. If the package becomes invalid between preparation and the first reservation, the caller receives a `PolicyDenied` stating that the model call was not made. The ledger has no hold for that request. If a commit acknowledgement is lost, `ObservationUnconfirmed` carries the identity to read back.

For structured output, set `output_schema` on the trusted destination configuration. The builder stores it on the package, includes it in the content digest and supplies it when counting the complete input. A change to that schema requires a new projection. A provisional checkpoint-one package must also be rebuilt before its first model call.

The context-backed `ModelInputRecord` carries the package reference, render format, exact wire digest and observable non-package framing. `await service.reproduce(ctx, task, record_ref)` returns `available` with the verified original bytes or `erased` with no bytes when a package item has been erased. Unobservable provider-side transformations remain labelled in the record.

Use `BudgetedCalls.complete(ctx, budget, target, source_ref)` for a task's original prompt or current caller-authored specification. The configured `DirectTaskModel` supplies the provider, destination, model name and classification. The service reads the revision under the caller's access, verifies its binding to the budgeted task and constructs the messages. Specification and profile proposals use fixed framework instructions and schemas. A task call containing source or tool text takes a context package. The direct entry refuses caller-assembled messages and model-derived specifications. Embeddings and provider conformance fixtures retain their direct interfaces.

Checkpoint three covers reopen, diff, reader placeholders, deletion-driven erasure, invalidation and the inspector. [Task card](https://github.com/FBAMBOO/eaief-product/issues/56) · [Direct task completion ruling](https://github.com/FBAMBOO/eaief-product/issues/56#issuecomment-7453168431)
