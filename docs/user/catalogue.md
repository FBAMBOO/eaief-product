# Catalogue

## S2 reference histories

Run `python datasets/generate.py --output <new-directory> --seed 41`. Under `S2/`, the three SQL sources contain the observations, definitions and station roster for the sample-count question. The existing `answer-key.json` describes the metric at two different knowledge times.

`catalogue-traps.json` adds ten identifiers and the source observations used to test matching and resolution. Pass identifiers through exactly as supplied. Two namespaces use the same local key and display name. Case, a trailing space and the Kelvin sign each distinguish another identifier. A maximum-confidence proposal links the two identically named stations in the input only as a suggestion. A registered rule reassigns one identifier at a period boundary. A later human decision records that the endpoints of a three-identifier chain are distinct.

The accompanying `catalogue-answer-key.json` enumerates each pair at 30 combinations of valid and recorded time. The `linked` pairs must resolve as equivalent. The `distinct` pairs form the denominator for the false-merge rate. The `ambiguous` pairs belong to a component with contradictory identity decisions. The explicitly distinct endpoints also remain in `distinct`, so a merge of those endpoints counts as a false merge.

The reading history uses integer periods on both axes. Starts are inclusive and ends exclusive. A null end extends forward. At valid period 2, knowledge period 3 has two contradictory witnesses. Knowledge period 4 has two agreeing witnesses after the late correction. At knowledge period 5 the correction has been withdrawn. The independent reading still applies at valid period 2, and valid period 1 has no final witness. Each expected reading includes the precise source record identifiers supporting the outcome.

## Resolving evidence

The development platforms are Linux and Windows. Construct `Catalogue(sources)` with the configured WP-05 `Sources`. Every public operation accepts a request context. Register a binding with `await catalogue.register_binding(ctx, source_ref, binding)`, then call `await catalogue.derive(ctx, source_ref, binding.type_key, limit)` with a new request ID for each batch until it returns zero. Reusing a request ID replays the recorded result of that administrative request. A batch processes up to one next notice per object. Its evidence, positions, validation notices and audit commit together. The default batch limit is 100 and the maximum is 1,000. Each binding replays information-object notices independently of outbox delivery to other consumers.

A binding names an exact tenant type version and top-level properties. For example, the following declaration interprets original JSON bytes using a registered finding schema. The selected subject field contains an array of distinct exact identifiers. Use `json_array` for an array of records and `payload` to read fields from a registered typed information-object payload. An array item has a citation ending in its zero-based position. Catalogue code checks the pinned source, snapshot, locator, access decision, original byte count and digest. Every witness identifies an immutable evidence revision and, through it, one information-object revision.

```json
{
  "type_key": {"tenant": "workshop", "name": "workshop.finding", "version": "1.0"},
  "input": "json_object",
  "subjects": "subjects",
  "predicate": "predicate",
  "conclusion": "conclusion",
  "status": "status",
  "valid_from": "starts",
  "valid_until": "ends"
}
```

Field names begin with an ASCII letter, contain letters, digits or underscores, and identify distinct declared properties. The status field accepts `draft`, `final` or `withdrawn`. Omitting a time-field binding uses that endpoint of the information object's validity. An absent or null bound end is open. World time and recorded time both use UTC microseconds with inclusive starts and exclusive ends. The projection records when it learns the observation. A newer revision of the same object closes the earlier recorded period in the same transaction. A correction needs a strictly later instant than its predecessor. A source retraction preserves earlier answers. Quarantining an object withholds its witnesses at all knowledge times until restoration.

Call `await catalogue.resolve(ctx, subject, attribute, as_of, known_at)`. Pass a string for one identifier or a tuple for a set. Both instants are required. Knowledge time may extend through the current injected clock and world time may extend into the future. The pinned source registration must cover the exact predicate and every requested subject. Candidates with one RFC 8785 canonical value give a `Fact` with all witnesses. Different canonical values give a `ConflictResult` with every competing witness. A source may agree with or contradict itself.

| Unknown reason | Meaning |
| --- | --- |
| `no_record` | No evidence matches the requested subjects, predicate and times. |
| `not_final` | The authoritative evidence at those times has draft or withdrawn status. |
| `no_authoritative_record` | The source registrations do not cover the claim. |
| `witness_withheld` | A needed object is withheld by the source or the binding rejected its replacement. |
| `ambiguous_subject` | A local key names several entities, or an identity chain contradicts a recorded distinct decision. Readable candidates are listed. |
| `restricted` | A needed witness is outside the caller's access. Only readable, available witness references are returned. |

Reading requires an ordinary permit and uses the active policy lattice and the principal's stored `clearance` attribute. Its default is `public`. An object's nonempty ACL must contain the caller's principal identifier or an enabled role name. An empty list adds no restriction to the classification and action checks. Both the historical object and the current head must permit access. A contradictory private record therefore prevents delivery of a public fact. A classification absent from the governing lattice makes its witness unreadable. The same checks apply to identity, definition and conflict-decision witnesses.

A binding can name a `predecessor` field containing an exact evidence reference. Its new observation must cover the same set of subjects and predicate with registered authority. A cross-object correction closes that one predecessor in the insertion transaction. Use an explicit effective start when a newly received document reports an earlier event.

The database serializes catalogue writes per tenant. The writer reads the tail of the ordinary policy audit and assigns an instant later than the previous catalogue write and every previously served knowledge time. Several rows in one derivation batch share that instant. A frozen or backward clock can place the next commit a microsecond ahead of physical time. A correction at its predecessor's physical tick can be retried with the same unconsumed notice. Reads take a consistent tenant snapshot. A repeated historical answer can be withheld when present access or quarantine standing changes.

## Matching entities

Register `eaief.entity` descriptions with a stable identifier, namespace, local key and display name. `suggest_matches(ctx, subject, as_of, known_at)` returns proposed pairs and their supporting descriptions. Matching a local key or a display name scores 0.5. Matching both scores 1.0. `propose_equivalence(ctx, left, right, confidence, witness)` records a pair-specific suggestion. Neither form changes the identity graph.

An administrator can call `register_rule(ctx, source_ref)` to authorize the registered source's final, scoped `eaief.equivalence` observations. An administrator can also call `decide_equivalence(ctx, witness, "same", start, end)` or record `"distinct"`. Each decision needs evidence about both exact identifiers and must fit its effective span. The resolver follows applicable authoritative links at both supplied times. An incompatible distinct decision makes the component ambiguous. An unqualified local key such as `kiln` can return several candidates. Use the qualified identifier to select the intended station.

For directed relations, `relations(ctx, source_identifier, predicate, as_of, known_at)` returns the matching relation references. `read_relation(ctx, ref, as_of, known_at)` returns the governed record. Its evidence identifies the information-object revision, source registration, snapshot, locator and original bytes. An imported relation can be traced to a JSON pointer such as `model.json#/relations/0`.

## Conflict administration

Contradictory final witnesses open a `Conflict` and publish its opening in their writing transaction. A replay of that witness set reuses the opening. The resolver also detects a contradiction from the observations if an aggregate is unavailable. To adjudicate an existing conflict, pass its current reference, one of its witnesses and the effective span to `resolve_conflict(ctx, conflict, prevailing, start, end)`. The decision appends a resolved revision, publishes the transition and preserves every competing witness. Before the decision's recorded time, or outside its effective span, the original contradiction still applies. Further contradicting evidence can reopen the conflict. The permitted transitions are `open → resolved` and `resolved → open`.

A definition may declare a `comparison` object. Mode `exact` uses canonical JSON equality. Mode `casefold` compares string case folds. Mode `absolute_tolerance` compares the largest and smallest numeric values against its nonnegative `tolerance`. Use `metric(ctx, subject, name, as_of, known_at)` to sum the component attributes named in a versioned definition's `terms` list. The answer cites the definition and all component observations. A missing definition returns `unknown/no_record`.

## Importing a local model

Register a filesystem source with an administrator-assigned authority scope, validate it and activate it. Place the model under its registered root and call `import_semantic_model(ctx, source_ref, "model.json")`. The WP-05 connector snapshots the registered directory. The catalogue projects only the selected relative JSON file. The format has exactly three top-level fields. Use empty arrays when the model supplies no definitions or no relations.

```json
{
  "version": 1,
  "definitions": [{
    "subjects": ["sample-count"], "predicate": "definition", "status": "final",
    "valid_from": "2025-01-01T00:00:00Z",
    "conclusion": {"terms": ["accepted", "provisional"]}
  }],
  "relations": [{
    "subjects": ["east-unit", "west-unit"], "predicate": "neighbour", "status": "final",
    "valid_from": "2025-01-01T00:00:00Z",
    "conclusion": {"source": "east-unit", "target": "west-unit"}
  }]
}
```

Both arrays use registered version 1.0 schemas. Each row can add `valid_until`. Extra fields, external references, executable expressions and nonlocal source locators are outside the format. A rejected replacement withholds the dependent projection. The S2 observations and definitions can be used directly without importing a model.

## Permissions and cost

Single reads, homogeneous claim batches and historical batches use the ordinary `catalogue.resolve` permit. Every query supplies both instants. `resolve_many` uses common coordinates and `resolve_history` accepts up to 1,024 individual subject, predicate and time tuples. All answers in a batch share one snapshot. Administrative actions are `admin.catalogue.binding.register`, `admin.catalogue.derive`, `admin.catalogue.rule.register`, `admin.catalogue.equivalence.propose`, `admin.catalogue.equivalence.decide`, `admin.catalogue.conflict.resolve` and `admin.catalogue.model.import`.

A reader obtains a stable snapshot after its ordinary policy permit. On SQLite a competing writer can produce a retryable storage conflict immediately. The store restores the connection's configured busy timeout before reuse. PostgreSQL uses a shared tenant lock within the reader's deadline.

An exact temporal lookup costs a tenant-and-claim B-tree seek plus scanning the indexed history prefix and loading applicable witnesses. For an authoritative alias, the resolver checks the indexed predicate's applicable observations against the identity graph. The identity graph is built from visible rules, entity descriptions and decisions in the tenant. Every delivered result checks the current access and withholding of every witness it depends on. The scale test bounds the complete governed lookup at five seconds for a single subject with 5,000 records. It times the read after storing the original JSON archives and their indexed evidence.

EAIEF runs neither `ANALYZE` nor `PRAGMA optimize` on its SQLite catalogue. When an operator refreshes catalogue statistics with either command, dense and skewed lookups in the measured build without STAT4 switch to the tenant primary-key index and return the same answers. Tests used 5,000 and 50,000 rows (5,001 and 50,001 with a rare claim). At 50,001 rows the rare-claim median rose from 78.64 to 116.26 ms in the developer run and from 89.71 to 122.48 ms in independent review. These one-host warm-file timings carry no performance threshold. [Measurements](https://github.com/FBAMBOO/eaief-product/issues/46#issuecomment-7435476243) · [Independent review](https://github.com/FBAMBOO/eaief-product/pull/47#pullrequestreview-6202153846)

Each binding scans tenant information notices independently. On a local Linux run, one ingested JSON array yielded 32 durable observations in 0.472 s on SQLite (67.9/s) and 0.523 s on PostgreSQL (61.2/s). The measurement includes authorization, verified archive reads, type validation, conflict checks, publication and commit. It excludes source ingestion. Throughput varies with unrelated notices, the number of identity rules and the number of overlapping observations.
