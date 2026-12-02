# Catalogue

## S2 reference histories

Run `python datasets/generate.py --output <new-directory> --seed 41`. Under `S2/`, the three SQL sources contain the observations, definitions and station roster for the sample-count question. The existing `answer-key.json` describes the metric at two different knowledge times.

`catalogue-traps.json` adds ten identifiers and the source observations used to test matching and resolution. Pass identifiers through exactly as supplied. Two namespaces use the same local key and display name. Case, a trailing space and the Kelvin sign each distinguish another identifier. A maximum-confidence proposal links the two identically named stations in the input only as a suggestion. A registered rule reassigns one identifier at a period boundary. A later human decision records that the endpoints of a three-identifier chain are distinct.

The accompanying `catalogue-answer-key.json` enumerates each pair at 30 combinations of valid and recorded time. The `linked` pairs must resolve as equivalent. The `distinct` pairs form the denominator for the false-merge rate. The `ambiguous` pairs belong to a component with contradictory identity decisions. The explicitly distinct endpoints also remain in `distinct`, so a merge of those endpoints counts as a false merge.

The reading history uses integer periods on both axes. Starts are inclusive and ends exclusive. A null end extends forward. At valid period 2, knowledge period 3 has two contradictory witnesses. Knowledge period 4 has two agreeing witnesses after the late correction. At knowledge period 5 the correction has been withdrawn. The independent reading still applies at valid period 2, and valid period 1 has no final witness. Each expected reading includes the precise source record identifiers supporting the outcome.
