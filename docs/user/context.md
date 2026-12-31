# Context packages

A context package records the input selected for one task, stage and destination adapter. Its revision identifies a particular stored build. Its `content_digest` identifies the selected content independently of the caller's request ID and build time.

## Building a package

Construct a `ContextService` with the requirements service and a deployment mapping from adapter references to `ContextDestination`. Each destination names its policy resource, model, tokenizer version and local `count_tokens` operation. Set a token budget on the destination or in `ProjectContext`. A command budget takes precedence. `ContextBudget(maximum=None)` explicitly permits an unlimited build.

Call `await service.project(context, command)` with the task, stage and adapter. The service reads the latest published sufficiency report for precisely that task and stage.

| Input | Result |
| --- | --- |
| `ready`, `conditional`, `not_applicable` | Eligible report. The package carries its conditions, open gaps and recorded witnesses. |
| `blocked`, `awaiting_input`, `not_evaluated` | A `decision` block naming the stored decision. |
| A new task without an evaluation | A `no_report` block. |
| Changed specification or profile, missing hard witness, or an older report without evaluation coordinates | A `stale` block. Evaluate the gate again. A report stored before gate results were published returns a block with no decision. |
| A hard witness with only empty or whitespace-only cited segments | A `blank_text` block naming the gate decision. This can occur even when the report says `ready`. |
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

For structured output, set `output_schema` on the trusted destination configuration. The builder stores it on the package, includes it in the content digest and supplies it when counting the complete input. A change to that schema requires a new projection. Rebuild a package that lacks the configured model or render format before using it for a model call.

The context-backed `ModelInputRecord` carries the package reference, render format, exact wire digest and observable non-package framing. `await service.reproduce(ctx, task, record_ref)` returns `available` with the verified original bytes or `erased` with no bytes when a package item has been erased. Unobservable provider-side transformations remain labelled in the record.

Use `BudgetedCalls.complete(ctx, budget, target, source_ref)` for a task's original prompt or current caller-authored specification. The configured `DirectTaskModel` supplies the provider, destination, model name and classification. The service reads the revision under the caller's access, verifies its binding to the budgeted task and constructs the messages. Specification and profile proposals use fixed framework instructions and schemas. A task call containing source or tool text takes a context package. The direct entry refuses caller-assembled messages and model-derived specifications. Embeddings and provider conformance fixtures retain their direct interfaces.

## Reading a version

Use `await service.inspector.versions(ctx, task)` to list the exact package references the reader can open. A revision belongs to one task, stage and destination. A build takes more work as the task accumulates versions because it compares the new version with every earlier one in both directions. Open a specific revision with `await service.reopen(ctx, task, reference)`. Reopening checks the stored bytes and the reader's present permissions. It never reruns the sufficiency evaluation or substitutes a newer revision.

The result includes the package header and ordered items. Each visible item has its evidence revision, segment locator, source revision, the access decision recorded when the source was captured and the decision permitting the current read. A reader who loses access to an item sees only its position and the state `withheld`. The verification result for that partial view is also `withheld`. Losing permission to the task or package gives the same missing-package response as an unknown reference.

Use `await service.diff(ctx, task, previous, current)` to compare two stored versions. A retention has the same evidence revision, segment locator and packaged text. Its old and new positions show whether it moved. Each replacement is one entry with the old and new positions. The `replacement_kind` field explains what changed.

- `revision` means the two packages cite different revisions of the evidence at the same locator. The entry identifies both revisions.
- `text` means the same evidence revision and locator supplied different text to the two packages. For example, an optional item can contain a short excerpt, then become required and supply the full cited segment. The entry identifies the evidence once and lists the compression steps recorded on each side, in order.

Each replacement shows `before_pinned` and `after_pinned`. A pinned side contains the full cited segment, byte for byte. If both versions pin the same evidence revision and locator, the item is retained and its positions show any move.

The other entries identify additions, invalidations and removals, with a reason for each removal. For all five classes, each stored entry has one entry in your comparison. If you lack present access to either side, that entry contains only the state `withheld`. It reveals no class, position, reference, reason, locator, compression steps or pin status. You can see how many entries involve withheld items. The package views show the withheld positions. An entitled reader can still compare the originally packaged text after erasure using its verified stored digest. Erased text cannot be recovered from that comparison.

## Invalidation and deletion

Withdrawal or supersession of catalogue evidence, revocation of a source, and deletion of an object invalidate dependent packages. The original version stays available for inspection. A model call needs a valid version. Evaluate the current evidence and build again to obtain the new version. A caller with administrative permission can invalidate a dependency through `service.invalidate(ctx, cause, reason)`.

Withholding and changes of access take effect on the next read. They preserve the stored bytes. A source tombstone clears that object's item text in every dependent package. A legal hold prevents the tombstone and the erasure. A deletion refused by a hold stays refused: repeating that command with the same request identifier or the same idempotency key returns the original refusal, also after the hold has ended. Send a new command to delete. A reader who retains access sees the state `erased`, the surviving items and the original identity, digest and accounting. Whole-package verification reports `not verifiable: erased item`. The surviving bytes still have individual integrity checks.

## Inspecting a model call

Open the package behind a model input with `await service.inspector.from_input(ctx, task, input_record)`. Follow each visible item's evidence and source references and its access decision. The package header includes the token counts and their labels, strategy versions, destination and egress decision. `await service.inspector.calls(ctx, task, package)` lists the input and observation references, exact input digest, call state and labelled usage. An incomplete reservation appears as incomplete, with unknown usage. The input record retains its original digest after deletion. Exact reproduction then yields `erased` with no bytes.

## Writing an ordering strategy

An ordering implementation supplies a repeatable tuple of strings for each item. For example, this implementation sorts by segment locator inside each mandatory group.

```python
class LocatorOrder:
    def key(self, item):
        return (item.locator or "",)
```

Expose a factory with a versioned `PluginManifest` in the `eaief.context.ordering` entry-point group. Declare the `ContextOrdering` port, the `deterministic` capability and a configuration schema. Select its name, version and settings in the destination configuration. The service preserves mandatory groups and breaks ties by evidence identity, revision and locator. A compression factory uses `eaief.context.compression` and `ContextCompression`. Declare losslessness, the derivation (`identity` or `prefix`) and the maximum character count for a prefix. Implement `apply(text)` accordingly. Pins retain their complete original text. The service checks the result against that declaration before counting and publishing the input.
