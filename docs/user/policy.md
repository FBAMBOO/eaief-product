# Authoring and enforcing policy

A service calls `await enforcement.enforce(ctx, action, resource, attributes=..., supported=...)` before opening its business transaction. Supply a tenant-bound `Ref` and a `JsonObject` of resource attributes. `supported` is the set of obligations this enforcement point can actually perform. The returned `PolicyDecision` identifies the policy revision, matched rules and obligations. Perform every returned obligation before the protected effect.

Construct `Enforcement(store, clock, engine_factory, timeout=5)` from `eaief.services.policy`. For the built-in interpreter use `lambda: BuiltinEngine(clock)` from `eaief.adapters.policy.builtin`. The clock, store and factory are explicit application dependencies. Each decision reads the active address, principal revision and enabled roles in a short read transaction, then evaluates with the transaction closed. The audit writer reads the address and identity again. A change discards the earlier result and starts a new evaluation within the remaining deadline. Only a result that still matches at commit can reach the caller. Each process reuses compiled policy by immutable content address. An enforcement instance retains the installed revisions it has evaluated for its lifetime. Activation and rollback reuse those revisions. The service obtains role and attribute claims from storage.

## Bundle language

The three required top-level fields are `rules`, `lattice` and `destinations`. This example grants report reads with a masking obligation. Include administrative rules from the shipped bundle when administrators need to retain the ability to change policy.

```yaml
lattice:
  default: internal
  levels:
    public: []
    internal: [public]
    restricted: [internal]
destinations: {}
rules:
  - id: read-reports
    action: report.read
    kind: information
    effect: permit
    when:
      - {attribute: principal.roles, op: contains, value: reader}
      - {attribute: resource.attributes.state, op: equals, value: published}
    obligations: [mask]
```

| Element | Meaning |
| --- | --- |
| `id` | Unique rule name of up to 96 characters, beginning with a letter. Letters, digits, underscores, dots and hyphens are accepted. |
| `action` | Use an exact name, a namespace prefix such as `report.*`, or `*`. For a forbid, `*` matches every action, including administration, and a prefix matches every action under it. To permit an administrative action the selector must start with `admin.`, for example `admin.key.issue`, `admin.key.*` or `admin.*`. A bare permit wildcard grants ordinary actions only. |
| `kind` | Registered reference kind, or `*`. The default is `*`. |
| `effect` | `permit` or `forbid`. Any matching forbid wins. An empty set of matches denies. |
| `when` | List of conditions. All must match. An empty list matches the selector unconditionally. |
| Condition | Supply `attribute`, `op` and exactly one right operand. Use `value` for a literal string or `value_attribute` for an attribute path whose value is a string. `equals` compares two strings. `contains` takes a list of strings on the left and a single string on the right. |
| Attribute paths | `principal.id`, `principal.roles`, `principal.attributes.NAME`, `resource.id`, `resource.kind`, `resource.attributes.NAME`, `context.purpose`, `context.control_mode`. Attribute names address JSON data. |
| `obligations` | Names attached to a permit. The decision returns the sorted union of matched permit obligations. A forbid cannot carry obligations. |

For owner-only reads use `{attribute: resource.attributes.owner, op: equals, value_attribute: principal.id}`. For group membership use `{attribute: principal.roles, op: contains, value_attribute: resource.attributes.group}`. A missing or incorrectly typed operand on either side denies the entire decision, including in a forbid rule. The installed authoring schema is `eaief/services/policy/bundle.schema.json`.

Every otherwise applicable rule has its operands checked, including terms following a false comparison. Missing or ill-typed attributes cause a denial with the attribute name in the authorised explanation. Quote string literals that YAML would interpret as booleans, numbers or dates. Use only ordinary mappings, sequences and string scalars. Duplicate keys, unknown fields and multiple documents are refused.

The safe loader limits input and expanded scalar content to 65,536 UTF-8 bytes, nesting to 24 and nodes to 4,096. These bounds also apply during alias expansion. Each bundle has at most 128 rules, each with at most 16 comparisons and 16 obligations. The finite order supports up to 64 levels, and the bundle can name up to 128 destinations. Parse or validation failure leaves the active policy intact.

Each use of a knowledge item needs a permit for `knowledge.use` for the principal of the task that uses it. The packaged bundle does not grant it. An installation upgraded with its old policy therefore uses no knowledge, unless one of its rules already permits the action (for example `*` or `knowledge.*`), until a rule such as `{id: use-knowledge, effect: permit, action: knowledge.use}` is added.

The pass that carries the loss of a knowledge item on to what rests on it needs a second permit, `knowledge.notice.apply`, for the principal it runs under: the tenant's coordinator, or its entry in `Runtime.notice_contexts`. The packaged bundle does not grant this one either. Add both rules when you permit the use of knowledge:

```yaml
  - {id: use-knowledge, action: knowledge.use, effect: permit}
  - id: carry-losses-on
    action: knowledge.notice.apply
    effect: permit
    when:
      - {attribute: principal.id, op: equals, value: pri_01941f29-7c00-7000-8000-000000000001}
```

Without the second permit, tasks and deliveries that used the lost item itself are told in the commit of the loss. Those that used an item resting on it are told only once the pass may run. Until then nothing wrong is delivered: the items keep the state `active`, but every new use and the gate of an open task refuse them. Each refused attempt is in the audit, and `Tasks.serve` reports it as the warning `eaief.knowledge.notice.refused` with the action and the principal. The wait between attempts doubles up to one day. A changed policy makes the next attempt due at once.

## Classification and risk

For each level, list the levels immediately below it. The graph must be acyclic and every edge must resolve. The `default` applies when the resource omits its classification. An explicit unknown level denies. To configure egress, put the destination's `dst_` UUIDv7 identifier in `destinations` as a key and its classification ceiling as the value. Pass its `other_registered` reference to `egress` or `egress.*`. The resource classification must be equal to or below that ceiling. A missing destination, wrong reference kind or incomparable pair denies, including when a permit rule matches.

`classify_risk(lattice, effect, classification, scope)` returns the highest of the three ranks below. A level's classification rank is the number of its distinct strict lower levels, capped at three. Unknown input in any dimension takes rank three.

| Rank | Risk | Side effect | Scope |
| --- | --- | --- | --- |
| 0 | low | none, read | single |
| 1 | moderate | reversible_write | group |
| 2 | high | external_communication | tenant |
| 3 | critical | irreversible_write | external |

## Revisions, audit and errors

Use `Policies(enforcement).install(ctx, tenant_ref, yaml_text)` to store validated policy and receive its `sha256:` content address. `activate(ctx, tenant_ref, address)` selects a stored revision. Roll back by activating an earlier address with a fresh request ID. The active bundle grants each administrative action independently. Bootstrap activates the packaged rules bound to the chosen bootstrap role, which grant administration and explanation. After a mutation, the service checks the same actor, action, arguments and target against the staged state. This administrative post-change check runs inside the writer so it sees the mutation. Losing authority rolls the mutation back, records a denial and raises a 409 conflict. An explicit `acknowledge_lockout=True` allows the authorised change to commit. Activation records the new address and the authorising decision in the same transaction as the active pointer.

The decision, its detailed chained audit record and its outbox notices commit together before delivery. The audit retains the raw effect and obligations, the delivered effect, rule names, operand evidence and bundle digest. An inactive tenant policy uses a stored empty bundle for its recorded refusals. `await enforcement.explain(ctx, decision_ref)` requires a separate `policy.explain` permit. Public policy refusals use status 403 and the stable problem type `urn:eaief:problem:policy-denied`.

If the SQLite reader worker exits before entering its target, enforcement cannot read authority. It withholds the result and raises `StorageWorkerUnavailable` (503, `urn:eaief:problem:storage-worker-unavailable`). This problem has no decision ID. The failure warning records the reader phase. A policy denial still returns 403.

SQLite already holds the writer after `BEGIN IMMEDIATE`. PostgreSQL takes a tenant-scoped advisory lock for writers and a shared lock for read units. An outer transaction that holds a conflicting lock prevents a second audit writer from committing. Call enforcement first. On contention or write failure the caller receives a bounded refusal. If no transaction committed, its problem identifier has no stored decision. A cancellation after the database has committed can leave a verifiable permit record without a permit reaching the caller. The driver busy timeout also bounds lock acquisition. An administrator can verify the chain with `eaief audit verify --tenant "$TENANT"`.

The engine shares one third of the remaining enforcement deadline across load, decide and explain. The rest is reserved for revalidation and the audit commit. If the engine exceeds its budget, the caller receives a 403 `urn:eaief:problem:policy-denied` problem. The writer records a denial when it can commit within the overall deadline. If the writer also times out, enforcement still refuses the action.

An internal enforcement refusal emits the structured warning `eaief.policy.enforcement.failure` through `Telemetry.log`. It reports `exception_type` (the exception class name), `phase` and `elapsed_seconds` in addition to the storage diagnostics below. The last field maps each reached phase to monotonic seconds, summed across retries. The reader covers request preparation and the authority snapshot. Evaluation covers the policy decision. The optional retrieval phase prepares observations outside the writer. The writer acquires the audit transaction and rechecks authority. The record phase appends the decision, audit and outbox notices. Commit includes the deadline checks immediately before and after the write commits. An engine exception that produces a committed denial is reported as `evaluation`. Its times also include the subsequent audit and commit. Policy decisions themselves produce no failure warning.

The default `logging` telemetry adapter writes a JSON point at WARNING to the Python logger `eaief.telemetry`. Pass `telemetry=exporter` to `Enforcement` to use another implementation of the port. If export raises or exhausts the remaining request budget, the built-in adapter attempts the same local warning. A policy refusal contains the usual 403 detail and opaque decision ID.

An administrative change that times out emits `eaief.policy.change.timeout`. The warning and the pytest exception note both give the last phase, the elapsed monotonic seconds per reached phase (`elapsed_seconds`), the number of writer retries (`retries`) and the native exception class (`exception_type`). Before the final commit the public problem is `operation-timeout`. Once final commit starts it is `commit-outcome-unknown` and the caller repeats the same request to resolve it. Bootstrap, offline recovery and catalogue snapshot setup also report the reached phase on expiry. A successful change emits no timeout signal.

Both warnings include `request_id` and `storage_elapsed_seconds`. The latter sums monotonic seconds across attempts for each storage interval reached. Reader checkout ends when the connection is acquired. Begin includes binding the transaction context. Fetch covers authority and policy reads. Release covers transaction exit and close. Commit entry ends at the driver call. Driver time ends when the native SQLite commit finishes on its worker or the PostgreSQL driver returns on the event loop. Return time includes any remaining handoff to the event loop, close and the final deadline check. These intervals subdivide the existing timings. They do not identify what caused a stall.

The timings cover authorization, writer acquisition, authority and identity binding checks, request lookup, savepoint entry, the operation, staged evaluation, savepoint exit, request recording, audit and commit. `retry_authority` and `retry_binding` measure the writer exit before authorization starts again. For a change that enters enforcement, `authorization_elapsed_seconds` gives the inner decision phases summed across authorization calls. These seconds are included in `elapsed_seconds.authorization`, which covers the entire call. Repeated phases accumulate. The interrupted phase includes the time to unwind until the deadline is observed. A database call that finishes after its deadline retains its phase. The exporter receives no request context for this signal and shares the original deadline.

## Alternative engines

Policies are authored only in the portable language. Cedar and OPA evaluate rule conditions only. EAIEF performs rule selection and combination, assembles obligations for the caller and enforces the classification lattice. Native Cedar and Rego authoring is tracked in [issue #12](https://github.com/FBAMBOO/eaief-product/issues/12).

Resolve `builtin`, `cedar` or `opa` through the `eaief.policy` entry-point group, or inject an engine factory directly. The built-in and Cedar factories accept an empty configuration. Install the `cedar` extra for the native Cedar binding. Every native diagnostic error denies the decision. Install the packaged `eaief/adapters/policy/decision.rego` module on a trusted OPA v1 server. Configure its full decision URL ending in `/v1/data/eaief/policy/decision`, the allowed `hosts`, and optional `allow_http`, `connect`, `total` and `response_bytes`. The default connection and overall deadlines are two and five seconds, with a 65,536-byte response limit. A request carries the selected rule data and its epoch. Undefined, malformed, failed and late responses deny. The `opa` extra uses the core HTTP transport. The portable `policy_engine_kit.check_behaviour(engine, ctx, resource)` runs on a fresh engine.
