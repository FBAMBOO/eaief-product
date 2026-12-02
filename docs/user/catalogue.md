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
| `restricted` | A needed witness is outside the caller's access. Only readable, available witness references are returned. |

The actions are `catalogue.resolve`, `admin.catalogue.binding.register` and `admin.catalogue.derive`. Reading requires an ordinary permit and uses the active policy lattice and the principal's stored `clearance` attribute. Its default is `public`. An object's nonempty ACL must contain the caller's principal identifier or an enabled role name. An empty list adds no restriction to the classification and action checks. Both the historical object and the current head must permit access. A contradictory private record therefore prevents delivery of a public fact. Details of proposals, conflict decisions and semantic-model import will accompany those operations.

The temporal lookup uses a tenant, claim and recorded-start B-tree. Its worst-case work is logarithmic index seek time plus the matching history prefix and the cost of loading applicable witnesses. The public query also authorizes the caller and checks current witness access. The scale test times that whole operation with 5,000 records for one subject and a five-second ceiling. Fixture construction is outside the timed section.
