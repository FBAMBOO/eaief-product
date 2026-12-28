# Task specifications, profiles and sufficiency

A structured specification keeps its original fields and revision. A model may propose an objective, subjects, constraints, acceptance criteria and named fields from the original prompt. An ambiguity names its field and the clarification needed. A proposal supplies no evidence. Prompt content and passage text are data.

A profile is keyed by task type. The current head of a profile is in force when accepted or active. Raw and candidate revisions are proposals, verified revisions have technical verification only, and superseded and revoked revisions have left service. A separately authorised administrator can promote a candidate. A candidate can be measured while review is pending. An existing profile in force takes precedence. Reports pin the exact revision.

A requirement declares its priority, a selector and an evidence rule. Selectors name the registered type and revision, catalogue or retrieval channel, predicate and ordered task fields supplying the subjects. Every selected passage must cite the object revision of a registered record. Finality refers to that record. The evidence rule independently checks the authority domain, authorized subjects and predicates, minimum lifecycle status, age against the injected clock, and a minimum number of distinct source identities. Repeated passages or revisions of a source count once. A selector for an entity mapping checks the readable current entity identities. A definition can come from a registered ordinary source without a semantic model.

An entity-mapping selector requires a final mapping even when `record_status` is omitted, and validation rejects an explicit `draft`.

A final finding on the directed pair and tested proposition satisfies a finding requirement whether its conclusion is positive or negative. For example, a final finding that the contract was not approved lets a reviewer answer an approval question. A different requirement for proof that approval exists may bind its conclusion to a field. Agreement between an answer and a finding belongs to claim verification.

For an applicable unmet requirement, decide one reason in this order. An open conflict among eligible records or multiple current entities for an identifier is **conflicting**. Current records below the standing, authority or distinct-source requirement are **unverified**. Matching records that are too old, superseded or outside their validity are **expired**. A needed retrieval method or source that reported itself unavailable is **inaccessible**. A missing field, ambiguous value or unknown observation time is **unknown**. Otherwise the gap is **missing**. A withdrawn record carries no current evidentiary standing. A hidden record has the same outcome as no record. A requirement with no selector is unknown.

Required requirements are hard. Conditional requirements are hard when their predicate holds. A false predicate makes the requirement inapplicable. A predicate compares a named field using equality, inequality or containment. An unmet optional requirement contributes one condition naming the requirement. No other condition source is configured.

The decision order is **not_evaluated** for an absent or empty profile, **awaiting_input** for an unreviewed candidate or indeterminate applicability of a hard requirement, **not_applicable** when no hard requirement applies, **blocked** for an unmet hard requirement, **conditional** when every hard requirement is met and there are conditions, then **ready**. An explicitly ambiguous hard entity key awaits clarification. A key that actually maps to two readable, current entities blocks on a conflicting hard gap.

Consumers fetch one sufficiency report, read its decision and use its evidence or conditions. All reports have the same record kind, identifier prefix and event. The published `EvaluateGateResult` schema describes both wire forms. The original profiled `SufficiencyReport` wire schema remains available. When no profile exists, the profile field is omitted, the decision is `not_evaluated`, and a closed reason records whether derivation was disabled, denied or unavailable. An empty profile has its own reference.

A finding selector can be written as the following JSON value. The task supplies the two field values and the profile supplies the authority scope. In this example both the registered payload and its exact member must name the operator first and the inspected site second.

```json
{
  "channel": "catalogue",
  "type_id": "inspection.finding",
  "type_revision": 1,
  "subject_fields": ["operator", "site"],
  "predicate": "inspection-completed",
  "record_status": "final"
}
```

A profile can also name knowledge slots in its `knowledge` field. Whoever holds `admin.requirement.profile` decides through it what the tasks of a type select, and policy still decides each use. [Knowledge](knowledge.md)

Set `channel` to `retrieval` for a passage requirement. Supply the stored retrieval result references for that requirement to `evaluate`. The gate checks the originating plan, task, author, current permission and cited object revision. A source ACL obligation must still pass. The age test uses the source capture time and the injected clock, including the boundary instant. An indeterminate age cannot satisfy a finite age limit. Provide `as_of` for effective time and `known_at` for recorded knowledge when evaluating a historical task.

The specification and profile operations retain request identity. A repeated request with the same arguments returns its existing revision. The report includes the evaluated stage, every assessment, any unmet requirements and their reasons, and the conditions or clarifications the caller needs.

## Updating an existing catalogue

Finish the schema upgrade and replace the catalogue writers for this deployment. For each existing tenant, have an authorised administrator call `Catalogue.catch_up_entity_candidates(context, limit)` with `admin.catalogue.derive`. Give each new batch a fresh request identifier and repeat until it returns `True`. Replaying a request returns the original result. Choose a batch limit from 1 to 1,000 original witnesses examined. A new tenant starts with a complete, empty index.

While catch-up is incomplete, a gate evaluating an entity mapping raises `ConfigurationError` and stores no report. New derivations write candidate entries in their own transaction. Catch-up preserves the witness’s original knowledge time, including for closed records. An identity lookup uses final, authoritative mappings. A gate also needs to find readable drafts and records outside their source authority to explain an `unverified` gap. Only eligible evidence can produce an identity conflict or satisfy the requirement.

An optional requirement can have an applicability predicate. If its field is absent or ambiguous, the report records an `unknown` gap and a condition naming the requirement. An ambiguous entity key on an optional requirement has the same effect. A hard conditional predicate with an unknown field, or an explicitly ambiguous hard entity key, requests clarification.

## Default profiles

The distribution includes two English synthetic profiles in `eaief/data/requirement-profiles`. The source files are in `datasets/requirement-profiles`. Each JSON file supplies the profile ID, revision, task type, lifecycle status and ordered requirements. Each requirement has its own ID and revision. The installer takes tenant, author and creation time from the authorised request. A deployment selects a file explicitly. For example, in an installed distribution an administrator can install the S1 profile as follows.

```python
from importlib.resources import as_file, files

resource = files("eaief").joinpath("data", "requirement-profiles", "s1.json")
with as_file(resource) as path:
    profile = await requirements.profiles.install_configured(context, path)
```

| File and task type | Task fields and evidence |
| --- | --- |
| `s1.json`, Policy question | A governing passage cites a final registered policy for the directed `operator`, `site` pair. If `question_kind` is `finding`, the catalogue must also contain a final inspection finding for that pair. A positive or negative finding answers this requirement. The optional requirement asks for passages from two distinct source identities. |
| `s2.json`, Metric comparison | A final effective definition for `metric` and a unique mapping from `station` to a canonical subject are required. Separate observations bind that metric and subject to `reference` and `comparison`. If `question_kind` is `causal`, an authoritative finding for both periods is also required. |

The examples use the Workshop authority domain, its registered finding type and the subjects and predicates declared in the files. A deployment supplies its own versioned profile, source declarations and type bindings for a different domain. Sharing a subject field with a hard entity-mapping requirement binds dependent observations to the uniquely supported canonical subject. A task identifier that maps to several eligible subjects leaves the mapping conflicting. An explicitly ambiguous key and observations that depend on it await clarification. Set both the effective time and knowledge time to reproduce what was known before a late correction.

## Bounded enrichment

Construct `Enrichment(requirements, retrieval, ledger, planner, budget)` with the same policy service for all three operations. The planner receives the caller's context, current specification, requirement, gap and zero-based round number. It supplies WP-07 plans with explicit effective times, bound to that tenant, principal and task. `PlanTemplates({requirement_ref: (plan,)})` selects by exact requirement revision. Source and method selection belong to the deployment. Every retrievable gap needs at least one plan. Supply a `RoundBudget` declaring the consumed dimensions, a function that gives an upper bound for the complete deduplicated round, and a function that measures each dimension from the returned results. Configure the applicable ledger limits before calling the loop.

```python
outcome = await enrichment.run(
    context,
    gate_command,
    round_limit=3,
    deadline=deadline,
    as_of=effective_time,
    known_at=knowledge_time,
)
decision = outcome.report.decision
stop = outcome.run.stop_reason
```

A finite nonnegative integer round limit is required. Zero permits the initial and final assessments. The deadline is an absolute time on the injected clock. Effective time defaults to the start of the run. An explicit knowledge time stays fixed across evaluations. Otherwise each evaluation uses the current knowledge time.

Each round plans for open hard and optional gaps, coalesces identical keys across requirements, drops keys already executed, reserves the total bound, and runs the remaining plans through the caller's WP-07 retrieval service. It settles the observations and evaluates the requirements with the accumulated citations. A key digests the tenant, ordered sources and methods, query, filters, effective time, search limits and result-affecting options. It also binds the caller's authority and the applicable source, index or catalogue generations. A new envelope ID or call time leaves the key unchanged. Changed data can make the same query eligible again. A source generation that changes during execution raises a snapshot conflict.

| Order | Stop reason | When it applies |
| ---: | --- | --- |
| 1 | `sufficient` | No hard gap remains. The report still carries its own decision and conditions. |
| 2 | `awaiting_input` | All remaining hard gaps require clarification that retrieval cannot provide. |
| 3 | `deadline` | The clock reaches the deadline before starting the next round. |
| 4 | `round_limit` | The configured number of rounds has run. |
| 5 | `repeated_key` | Every proposed retrieval already executed in this run. |
| 6 | `budget_exhausted` | Admission at one or more applicable limits refuses the round. |
| 7 | `no_progress` | An executed round changes neither the gaps nor the evidence. |

The loop evaluates the gate again on exit. Use the stored report for sufficiency. The run records one stop reason, the ordered keys and plan references for each round, elapsed microseconds and spend by dimension, unit and measurement basis. A completed request can be replayed with the same arguments and current permission. Cancellation propagates to the caller. Incomplete calls leave expiring holds and produce no completed run. Reusing an unfinished request ID raises a conflict and avoids reissuing external work. Passage text supplies evidence only through the registered selector and the gate's access and standing checks.
