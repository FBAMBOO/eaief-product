# Governed actions

Use the execution broker for every tool operation. A successful submit answer means the target reported a result. Only a correlated readback with evidence can verify the intended effect.

## Install and register a capability

1. Install the adapter distribution and inspect `discover_plugins("eaief.tools")`. Match its name, version and `Tool` port to a tenant-visible `AdapterManifest` revision. Configure the target and its credentials outside the plan.
2. Declare a `Capability` with input and output JSON Schemas, side-effect class, permissions, cost unit, idempotency support and the exact supported optional operations. Use a new revision for changes. Do not claim idempotency unless the target durably deduplicates the key.
3. Construct the adapter with the installed factory or a trusted constructor. Supply the instance to `CapabilityRegistry` under the exact adapter reference. Submit `RegisterCapability` through the registry. Invalid schemas, unavailable manifests and missing binding support refuse registration.
4. Configure an execution route for the capability revision and target. Set its fencing domain, destination, classification and scope floors, stage, charge, lease, call and observation bounds, output limit, replay limit and secret references. A call of the built-in SQL tool can return up to 6 seconds after its timeout, because it waits for its connection to close ([Closing a store](persistence.md#closing-a-store)). For that tool, set a lease that outlasts the call timeout plus 6 seconds. Use separate read credentials when available. Only enable authoritative absence when the target can prove that no effect occurred for this execution after the call deadline.
5. Enable the relevant actions in policy. Provide the stage budget in the capability's cost unit. An unknown scope or classification cannot be authorised by a wildcard permit. The broker classifies risk from the registered revision.

## Plan, bind and approve

A plan revision names its predecessor and contains unique step keys, dependencies, criteria and capability revisions. Propose it through `Planning.propose`, then explicitly validate that head against a visible profile revision. Resolve concurrent head conflicts by reading the winner and proposing a successor. A new head needs fresh validation. A permitted validator who lacks plan read or capability use can cause a failed validation that withdraws the earlier authority. Grant validation permission accordingly.

Build an `ActionIntent` for one step with the plan and capability revisions, target, parameters, expected effect digest, idempotency key, classification and scope. The service hashes the canonical JSON of tenant, task, plan, step, capability, target, parameters, expected effect and key. A caller-supplied digest must agree. Reusing the tenant key with different content, scope or classification fails. Repeating the same action returns its stored execution.

Queue a `RequestExecution` with `ExecutionBroker.queue`. If its decision carries an approval obligation, bind a `RequestApproval` to the stored action digest, exact plan and policy decision. Use the approval policy addressed by that obligation. A policy is immutable tenant data addressed by digest. It specifies eligible principals, quorum, lifetime, separation from the requester, rejection behaviour and whether resumption requires fresh approval. Both behavioural choices are required. An unknown or additional obligation blocks the operation.

Each `DecideApproval` uses the authenticated principal and the digest of the exact binding. The service clock governs expiry. Each person gets one vote. An identical decision replays, a different one conflicts. No requester can approve their own action. A veto or an unreachable quorum closes the request according to policy. A non-veto policy permits further votes after quorum until consumption. Use `ExecutionBroker.submit` with the queued reference and request. The submission writer checks the current head and validation, intent digest, policy decision, unexpired quorum and fence. It consumes the approving set and commits the authorisation together.

Changes to the step, target, parameters, capability revision, expected effect or key invalidate the digest. Replanning or changing the governing decision also invalidates approval. `RevokeApproval` requires present read access to the vote and permission for `approval.revoke`. Any principal with both permissions may revoke. For a voter-only deployment, require the authenticated principal to equal the recorded approver in the policy governing revocation. Revoking even one vote before consumption closes the entire request. A later revocation records the reason and actor without undoing the execution.

## Read the journal and recover

Use `ExecutionBroker.read` for the durable state and `disposition` for the current outcome including correction. Both require current access. An execution leaves out `output`, the tool's reply, once an item of the context package its plan was proposed from has been erased. This holds for every broker call that returns an execution and for every reader. State, references and the digest of the stored revision stay, so the digest no longer matches the content returned: a client that serialises such a record and parses it again is refused, and nothing in the record marks the withheld reply ([issue #132](https://github.com/FBAMBOO/eaief-product/issues/132)). The stored record keeps the reply, and correction and recovery still work. Every journal point carries a fence, timestamp and decision, with a corresponding committed audit record. The submission entry precedes the transfer. Redacted details include deadlines, refusal information and receipt references. The broker treats returned values as untrusted, bounds their size and validates them against the registered output schema. Never treat returned text as executable instructions. A plan that a host proposes directly through `Planning.propose`, outside a task run, names no package. Its executions keep their reply, even if the host copied text from a package into the parameters.

| State | Operator action |
|---|---|
| `queued` | Check the approval request, policy and budget. Submit or cancel before the submission entry. |
| `failed_pre_submit`, `cancelled_before_submit` | No effect was authorised. Inspect the typed reason and journal detail. Correct the cause before requesting a new action. |
| `submitted`, `accepted`, `business_completed` | Look for a receipt. After lease expiry use recovery for incomplete attempts. |
| `unknown_effect`, `reconciling` | Preserve the key, journal and target evidence. Use `ReconcileExecution` for one execution or bounded `recover` for expired work. Check status and readback. Never retry a non-idempotent submission. An explicitly requested idempotent replay keeps the same key, requires a fresh journal entry and counts against its bound. |
| `verified` | Resolve the receipt to its observation, evidence and expected digest. |
| `effect_mismatch` | Compare the observed and expected effects. Distinguish a different effect from proven absence or a definite refusal. No automatic resubmission follows any of these. Require a new decision and approval for a new attempt. |
| `manual` | Freeze automated action. Ask the target operator for independent evidence, retain it and investigate before any new request. A write without readback support and exhausted observation attempts both require manual handling. |
| `compensating`, `compensated` | Follow the child execution and its own receipt. An uncertain child remains unresolved. |

A cancel after submission invokes the configured tool and needs readback. Request a correction with `RequestCompensation` only when a receipt shows an effect. An irreversible or unsupported correction has manual disposition.

### Request another compensation

Check the latest linked child before requesting another correction of the same original.

- A child in `failed_pre_submit` or `cancelled_before_submit` releases the original. After submission, only `effect_mismatch` with `target_refused` or `no_effect_observed` releases it. The first means a definite refusal. The second requires fresh, authoritative evidence of absence after the deadline.
- The broker keeps the original reserved while the child is unresolved, including during reconciliation and in `manual`. A verified child also blocks another correction of the original. For `effect_differs`, the child itself caused an effect. Investigate its receipt and direct any warranted correction at that child. Every other mismatch keeps the reservation.
- Once released, send a new request with its own intent, digest, idempotency keys, decision and any approvals required by policy. Repeating the old request returns its settled child unchanged. Concurrent new requests can admit only one correction.

The original's disposition follows the latest linked child. Earlier children, journals and receipts remain available. A verified original stays immutable. A mutable original may move from `manual` back to `compensating` under its own fence. Only a verified child with a matching receipt establishes `compensated`.

For review, follow the receipt's execution revision to its journal, decision, votes, request and binding. Resolve the intent, plan revision, step, capability and task. Verify the tenant audit chain and compare the independent target record. A definite refusal has no absence receipt. A fresh, authoritative readback after the deadline is required to establish absence.

## Write a Tool plugin

An installed plugin runs in the process and is inside the trust boundary. Review its code and dependencies. Grants protect against request data, caller mistakes and adapter mistakes. They cannot isolate hostile installed code.

Publish a callable factory under `eaief.tools` with a `PluginManifest` whose name matches the entry point. Supply a version, port `Tool`, capabilities and a Draft 2020-12 configuration schema. The factory accepts installation data. Never look up a callable, URL or statement from a request or plan.

Implement local `describe` and the five operations `submit`, `status`, `readback`, `cancel` and `compensate`. Implement `bind(grant)` by returning a fresh instance for this one invocation. Each operation enters `eaief.ports.tool_dispatch.handoff` with the original context, method and exact arguments. Perform a single exchange inside the transfer callback. Disable automatic retries. Forward the key and fence even for observations. Treat credentials as read-only, ephemeral values. Return a validated execution report with output under `value`, or a readback receipt correlated to that exact revision with resolvable evidence. Only the broker changes stored state.

Raise `ToolUnsupported` for unconfigured operations, `ToolObservationUnavailable` for missing observations and `ToolOutcomeUnknown` for ambiguous completion. Do not log request bodies, responses or credentials. Unexpected transport errors lose their original text at handoff. A grant is specific to its broker, invoking task, phase and execution. Copies, replays and fabricated handles fail before the transport.

| Installed factory | Configuration and transport |
|---|---|
| `http` | Declare a fixed POST URL per supported operation, allowed hosts, key, fence and credential headers. The route's `token` supplies the credential. The existing HTTP client applies address and size rules and follows no redirects. Optional `refusals` map decimal status strings to exact canonical JSON bodies. A definite refusal also requires the route predicate to accept that evidence. |
| `sql` | Supply the EAIEF store and distinct target database identities, and one declared SQL statement per operation. Use absolute resolved file paths for SQLite and database names for PostgreSQL. The route's `database` secret supplies the external async URL. Provision a dedicated role without access to the EAIEF store. Bind `:key`, `:fence`, `:execution`, `:revision` and `:parameters` as needed. The key and fence are required. Parameters arrive as canonical JSON. Return one JSON-encoded scalar. Never interpolate intent text. |
| `python` | Supply async callables at construction or map operations to installed `eaief.tool_callables` entry points. Each receives the authorised handoff and returns a JSON value. |
| `mcp` | Install `eaief[mcp]`. Set one fixed submit name and explicit names for any supported observation, business cancellation and compensation operations. Supply positive byte and page bounds. Supply an async session context manager at construction or a registered `eaief.tool_sessions` connector. It receives only the appropriate credentials and deadline and yields an initialised SDK client. Use a fixed destination, bounded transport, no retries and no credential logging. The key, execution, revision and fence travel in request metadata under `eaief`. |

HTTP and SQL receive the execution identity, revision, key, fence and parameters. Observations use the execution identity without submitting the original parameters. A readback must return the candidate receipt including the evidence references. The recipient should enforce the fence and deduplicate the key as declared.

### Remote schema discovery

Only the shipped MCP adapter implements optional `Discoverable`. After local description, egress permission, credential resolution and budget reservation, the broker issues a distinct single-use `DiscoveryGrant`. The adapter calls `discover_with`. Its handoff contains the deadline and read credentials only. The timeout covers setup, pagination, validation and cleanup and is limited by the remaining lease. Discovery uses the existing reservation, with zero charge for a refusal. It runs outside a store write transaction.

Only the tool named for `submit` is compared, including during discovery for later operations. The complete listing must contain that name exactly once and both schemas must match. The adapter limits cumulative encoded page bytes and the number of pages. Configure the connector to limit incoming frames too. This checks configuration drift. A hostile server can describe one schema and act differently, so output validation always applies.

A discovery refusal before submission leaves the approval usable, records `failed_pre_submit` and makes no tool call. The journal retains the schema digests and the specific outcome in `detail.discovery.reason`.

| Execution reason | Discovery outcome | What to check |
|---|---|---|
| `descriptor_mismatch` | `mismatch` | Compare the listed input and output schemas with the registered descriptor. |
| `discovery_failed` | `absent`, `ambiguous`, `oversize`, `pagination`, `unavailable` or `late` | Check the configured name, uniqueness, page and byte bounds, availability and deadline. |

During readback, each failed discovery counts as one unavailable observation even though it sends no `tools/call`. Failed listings and unavailable readbacks share the same `observation_limit`. Before the limit, reconciliation can still verify a matching receipt. At the limit the execution enters `manual` with `readback_unavailable`. Investigate the effect independently. Escalation does not establish whether an effect occurred. Failed discovery during status, cancellation, replay or compensation does not settle the execution or use a readback attempt.

### Run the kit

Use the sample at `tests/fixtures/workshop_tool/workshop_tool.py` and the local host in `tests/integration/test_tool_kit.py`. Call `eaief.ports.testing.tools.check_tool` with a fresh target, expected descriptor, authorised fixture calls, an independent key/fence log, effect counter and a synthetic secret canary. Supply the named submit, repeat, readback, ambiguity, unknown status, unknown readback, deadline and unsupported-operation cases. Invoke `check_tool_authority` separately for every method and `check_tool_redaction` for handoff and error representations. The standard storage suites use an in-process client double when the SDK is absent. The same cases run over real SDK memory streams when installed. Require the SDK explicitly for an adapter conformance run so a missing installation fails the checks.

```sh
uv sync --locked --extra dev --extra mcp
EAIEF_TEST_REQUIRE_MCP=1 uv run --no-sync pytest --no-cov tests/contract/test_tool_plugins.py tests/integration/test_tool_kit.py tests/integration/test_mcp_discovery.py
uv run --no-sync mypy --strict tests/fixtures/workshop_tool/workshop_tool.py
```

## Size store access

The operator entry point in `adapters/storage/operations.py` fixes the defaults at 5,000 ms and 15 claim sessions per store. It exposes neither setting, and closes the store within the default of `dispose_seconds` ([Closing a store](persistence.md#closing-a-store)). A custom composition root passes the same positive `timeout_ms` to `database_engine` and `SQLStore`, and `claim_capacity` to `SQLStore`. Count detached PostgreSQL claim sessions in addition to the application pool. The SQLite writer queue applies to one store object. SQLite arbitrates between objects and processes. A shielded native start can delay cancellation through the busy timeout and cleanup. A late reservation is discarded.

In the first coverage-enabled five-caller probe recorded in [the investigation](../development/wp-12-investigations.md#writer-admission-across-event-loops-and-real-wal-contention-164), the longest application write was 276.08 ms during the policy check for `execution.read`. Migration took 319.46 ms. Neither submit nor readback held a store write. These are measurements of that run, not a latency guarantee.
