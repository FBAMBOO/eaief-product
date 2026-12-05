# Task specifications, profiles and sufficiency

A structured specification keeps its original fields and revision. A model may propose an objective, subjects, constraints, acceptance criteria and named fields from the original prompt. An ambiguity names its field and the clarification needed. A proposal supplies no evidence. Prompt content and passage text are data.

A profile is keyed by task type. The current head of a profile is in force when accepted or active. Raw and candidate revisions are proposals, verified revisions have technical verification only, and superseded and revoked revisions have left service. A separately authorised administrator can promote a candidate. A candidate can be measured while review is pending. An existing profile in force takes precedence. Reports pin the exact revision.

A requirement declares its priority, a selector and an evidence rule. Selectors name the registered type and revision, catalogue or retrieval channel, predicate and ordered task fields supplying the subjects. Every selected passage must cite the object revision of a registered record. Finality refers to that record. The evidence rule independently checks the authority domain, authorized subjects and predicates, minimum lifecycle status, age against the injected clock, and a minimum number of distinct source identities. Repeated passages or revisions of a source count once. A selector for an entity mapping checks the readable current entity identities. A definition can come from a registered ordinary source without a semantic model.

A final finding on the directed pair and tested proposition satisfies a finding requirement whether its conclusion is positive or negative. For example, a final finding that the contract was not approved lets a reviewer answer an approval question. A different requirement for proof that approval exists may bind its conclusion to a field. Agreement between an answer and a finding belongs to claim verification.

For an applicable unmet requirement, decide one reason in this order. An open conflict among eligible records or multiple current entities for an identifier is **conflicting**. Current records below the standing, authority or distinct-source requirement are **unverified**. Matching records that are too old, superseded or outside their validity are **expired**. A needed retrieval method or source that reported itself unavailable is **inaccessible**. A missing field, ambiguous value or unknown observation time is **unknown**. Otherwise the gap is **missing**. A withdrawn record carries no current evidentiary standing. A hidden record has the same outcome as no record. A requirement with no selector is unknown.

Required requirements are hard. Conditional requirements are hard when their predicate holds. A false predicate makes the requirement inapplicable. A predicate compares a named field using equality, inequality or containment. An unmet optional requirement contributes one condition naming the requirement. No other condition source is configured.

The decision order is **not_evaluated** for an absent or empty profile, **awaiting_input** for an unreviewed candidate or indeterminate applicability, **not_applicable** when no hard requirement applies, **blocked** for an unmet hard requirement, **conditional** when every hard requirement is met and there are conditions, then **ready**. An explicitly ambiguous entity key awaits clarification. A key that actually maps to two readable, current entities blocks on a conflicting hard gap.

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

Set `channel` to `retrieval` for a passage requirement. Supply the stored retrieval result references for that requirement to `evaluate`. The gate checks the originating plan, task, author, current permission and cited object revision. A source ACL obligation must still pass. The age test uses the source capture time and the injected clock, including the boundary instant. An indeterminate age cannot satisfy a finite age limit. Provide `as_of` for effective time and `known_at` for recorded knowledge when evaluating a historical task.

The specification and profile operations retain request identity. A repeated request with the same arguments returns its existing revision. The report includes the evaluated stage, every assessment, any unmet requirements and their reasons, and the conditions or clarifications the caller needs.

## Updating an existing catalogue

Finish the schema upgrade and replace the catalogue writers for this deployment. For each existing tenant, have an authorised administrator call `Catalogue.catch_up_entity_candidates(context, limit)` with `admin.catalogue.derive`. Give each new batch a fresh request identifier and repeat until it returns `True`. Replaying a request returns the original result. The batch limit counts original witnesses examined. A new tenant starts with a complete, empty index.

While catch-up is incomplete, a gate evaluating an entity mapping raises `ConfigurationError` and stores no report. New derivations write candidate entries in their own transaction. Catch-up preserves the witness’s original knowledge time, including for closed records. An identity lookup uses final, authoritative mappings. A gate also needs to find readable drafts and records outside their source authority to explain an `unverified` gap. Only eligible evidence can produce an identity conflict or satisfy the requirement.

An optional requirement can have an applicability predicate. If its field is absent or ambiguous, the report records an `unknown` gap and a condition naming the requirement. An ambiguous entity key on an optional requirement has the same effect. A hard conditional predicate with an unknown field, or an explicitly ambiguous hard entity key, requests clarification.
