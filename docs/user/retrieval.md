# Retrieval and indexing

## Lexical queries

Construct `eaief.services.retrieval.GovernedIndex` with the application's policy enforcement service. It implements `eaief.ports.Index`. The migrated SQLite store selects candidates with FTS5. PostgreSQL uses its full-text parser and a tenant-scoped posting list. Both use the same score.

```python
query = SearchQuery(text="seal inspection", limit=5, as_of=inspection_time)
hits = await index.query(context, query)
```

Supply an explicit timezone-aware `as_of`. The query requires the ordinary `retrieval.query` permission. It uses the tenant, clearance and enabled roles established by the store. Each eligible hit carries its immutable information-object revision, captured segment locator and score. Resolve the reference to obtain the source, source locator, snapshot and access decision. A text match creates no catalogue evidence.

The query examines the source's current head, the indexed revision and the head revision in the same read transaction. Both revisions must pass the catalogue's object-read rule. A missing head, deletion or withholding excludes all revisions. The default view admits only the current revision with a lifecycle in service and a validity interval containing `as_of`. The upper bound is exclusive. `history=True` admits superseded, revoked and expired revisions with the applicable labels. A future validity start still excludes the revision. Access changes take effect before the maintenance consumer sees a notice.

Word matching uses Unicode case folding and word boundaries, splitting underscores. Search matches any distinct query word. For a word occurring `f` times in the segment, its contribution is `f / (1 + f)`. The score is the mean of these contributions over the query's distinct words, including zero for an absent word. Ties sort by object ID, revision number and segment locator. Excluded content supplies no weight or public count. With a limit of `k`, returned count is `len(hits)` and shortfall is `k - len(hits)`. An unsupported predicate raises `InvalidValue`. A lexical query cannot carry an explicit vector. Use the vector method to supply embedding coordinates.

## Projection maintenance

`upsert`, `delete` and `rebuild` require the corresponding `admin.index.*` action. Upsert accepts a captured segment of an `eaief.source_document`. An omitted locator can be resolved when exactly one stored segment has that text. A supplied locator must identify the same text. The source object provides access metadata. An entry's ACL cannot enlarge the audience. Delete addresses every segment of one tenant-local revision.

The Index port's `rebuild` accepts an asynchronous iterable. It stages a new generation separately, rechecks the administrative identity and publishes the new generation under the tenant's writer lock. A competing edit or rebuild invalidates the publish attempt. A producer failure keeps the previous generation available. Call `consume(context, limit=32)` to apply pinned WP-05 information-revision notices. Segment changes, the per-object cursor and the publication position commit together. A replay resumes from the stored position. Call `rebuild_from_store(context)` for recovery. It reconstructs entries from captured revisions, then atomically switches generations. Readers continue using the previous generation through an interrupted rebuild. Each plan result records the notice position used for the query.

## Storage and cost

Migration `0005` adds the tenant's segments and publication position. On PostgreSQL grant SELECT, INSERT, UPDATE and DELETE on `index_segments`, `index_positions` and `index_postings` to the restricted application role. All three force row-level security. The invoker-rights trigger derives postings from the native `tsvector`. Indexed equality narrows candidates before the `tsquery` recheck. SQLite's FTS5 index is external-content, addressed by the permanent integer key of the tenant-bound segment table. Use the Index port to read it.

Cost depends on the number of matching postings, the cost of joining their current heads and the word counts of eligible segments. Common words can select every segment. Scoring uses only query words and a single segment. Top-k selection uses a heap or a sort according to k. The scale test asks for one rare word among 10,000 segments and checks the native plan under the application identity. [Scale test](../../tests/perf/test_retrieval_lexical.py)

## Plugin conformance

An index author can run `eaief.ports.testing.index_kit.check_noninterference(adapter, context, cases, add_hidden)` on a disposable projection. Each `IndexCase` supplies a query and the expected ordered tuple of revision and locator pairs. Seed only readable, in-service entries. Supply a supported match and an empty control. The asynchronous `add_hidden` callback inserts excluded data into the same physical index, including data owned by another tenant. The kit repeats the original queries and compares canonical bytes for every hit field, order, returned count and shortfall. [Portable kit](../../src/eaief/ports/testing/index.py)

For two disposable tenants with positive matches, call `index_kit.check_scope_and_rebuild(adapter, caller, other, query, replacement)`. It verifies distinct tenant results, refusal of an unsupported filter and retention of both observations through a failed rebuild.

An embedder supplies an asynchronous `describe(context)` and `embed(context, texts)`. Its manifest declares its configured name, version and dimension. Each finite float32 vector must have that dimension and stay attached to the same input across batch sizes. The local `DeterministicEmbedder(name, dimension)` uses normalized feature hashing and makes zero network calls. Run `embedder_kit.check_behaviour(adapter, context, texts)` with two distinct strings.

A reranker's `rerank(context, query, hits)` receives only admitted hits. It may reorder them. The service compares the multiset of entire serialized hits and refuses any changed score, omitted occurrence or extra citation. Run `reranker_kit.check_behaviour(adapter, context, query, hits)` with two distinct hits. The kits ship in the wheel. [Ranking contracts](../../src/eaief/ports/ranking.py) · [External plugin controls](../../tests/contract/test_retrieval_vectors.py)

## Vector and fused queries

Install `eaief[vector]` for SQLite or `eaief[postgres,vector]` for PostgreSQL. PostgreSQL also needs the pgvector extension in the database and usage on its schema. SQLite loads the packaged sqlite-vec library on its connection, then disables the extension loader. The vector and hybrid methods return `unavailable` in a plan if the native vector capability is absent. The lexical method remains available. Each stored vector is bound to the identity and dimension declared by the configured embedder.

The product computes exact squared L2 keys from the stored and query binary32 coordinates in the same way on both backends. It examines every eligible vector before taking the nearest results. Equal distances sort by object ID, revision and locator. For `n` eligible vectors of dimension `d`, the distance work is proportional to `n × d`. A vector's reported score is `1 / (1 + distance)`. Naming both lexical and vector methods combines the two rankings once, at their first position in the plan. For rank `r` in each list, reciprocal-rank fusion sums `1 / (constant + r)` for that citation. The configured constant defaults to 60. Equal totals use the declared method priority, lexical then vector, comparing each method’s rank with missing ranks last. Remaining ties use object ID, revision and locator. The result records the tie configuration. Method-specific scores are retained alongside the fused score.

## Governed plans and citations

`Retrieval(index, sources=sources, max_expansion_depth=2)` accepts a first-revision `RetrievalPlan` for the current tenant and creator. Supply an explicit task and budget reference, named source revisions, a query, an ordered method list, a timezone-aware `as_of` and a positive `deadline_seconds`. `limit` caps all found citations. `per_source_limit` applies cumulatively across methods. The accepted stop conditions are `limit`, `deadline` and `first_result`. `first_result` stops after the first supported citation. Index filters support equality and inequality on `lifecycle_status`. The service rejects unsupported filters before contacting a connector.

```python
results = await retrieval.execute(context, plan)
citation = await retrieval.read_result(context, result_ref, as_of=inspection_time)
```

Each result identifies its plan, governing decision, source revision, method and outcome. A text or live hit supplies the object revision and locator. A structured result cites existing catalogue witnesses. `empty` means the query completed without an eligible match. `unavailable` records a source, native method or time budget that could not complete. `inaccessible` applies to a named source the caller may not query. A bounded ACL check can set `verification_bound_reached`. Exclusion counts and reasons go to the governed audit only. Rereading a historical citation reapplies the current reader's access and current standing to its references. It discloses no historical ranks, totals or verification budget counts.

### Live sources and ACL verification

Capture a new source version with the existing, separately authorized WP-05 ingestion operation before executing the plan. The following sequence gives the ingestion actor permission to acquire the source and the reader permission to query it.

```python
capture = await Ingestion(sources).run(ingestion_context, source_ref)
results = await retrieval.execute(reader_context, plan)
```

The live method calls the named connector's `search` against the pinned capture. Built-in snapshot connectors match case-folded locator text. Each returned record is checked against the manifest's identity, metadata and exact bytes. Only a captured object whose current head passes the reader's access rule can be cited. A quarantined or subsequently withheld locator supplies no citation. A source with no capture yields `unavailable`. Obtaining a newer capture is an independent WP-05 operation with its own decision, revisions and ingestion notices. Executing the plan writes none of those records. Live search may scan the manifest and candidate records. Independent source time slices leave remaining time for subsequent named sources.

Configure the `Sources` service to apply named-source access and to service the `verify_acl` obligation. If the connector advertises ACL verification and the decision requires it, verification uses the captured source locator before ranking. A refused call, verification error or verification timeout excludes that candidate. `verification_limit` bounds calls across the plan. Unverified candidates beyond the bound are excluded. Source checks run outside the tenant writer. The writer checks current authority and source standing before publication. [Source and verification controls](../../tests/integration/test_retrieval_sources.py)

### Catalogue and relations

For either structured method, supply `catalogue_query` with `subjects`, `predicate` and `known_at`, the knowledge-time bound. `as_of` selects valid time. A catalogue result carries the WP-06 resolution, including an unknown reason or conflict and its witnesses, under `method_details.resolution`. Document status and the registered source authority label text hits. Finding a document creates no catalogue support. Relation expansion takes one starting subject, a declared `expansion_depth` at or below the configured maximum, and follows witnessed directed relations and authoritative equivalences. It records each relation path and its existing witnesses. Work depends on the temporal candidates, the reachable edges and the declared depth and result limits. [Case 041 and positive control](../../tests/acceptance/test_retrieval_findings.py)

## Planner maintenance and deadlines

A rebuild stages its batches before refreshing projection statistics and publishing the generation. Upserts and maintenance batches of 32 or more entries also request a refresh. SQLite maintains its projection tables on the application connection. PostgreSQL works by default with the restricted application role alone. With no statistics capability it emits an INFO telemetry point named `eaief.retrieval.statistics.skipped` and completes the operation. Reads apply the same indexed query in either state.

To enable refresh, a DBA runs the shipped [operator SQL script](../../src/eaief/adapters/storage/postgres/projection_statistics.sql) as the owner of the three projection tables, with that protected schema first in the search path. The script creates a zero-argument, void-returning function with a fixed safe search path and revokes PUBLIC execution. Grant schema USAGE and EXECUTE on `your_schema.eaief_refresh_index_statistics()` to the intended role. The function can analyse only the three schema-qualified projection tables. It confers no table read or modification rights. Remove the EXECUTE grant to return to normal operation without refresh. A DBA can also schedule external maintenance. The application holds only its existing restricted connection.

Executable plans specify a positive deadline in seconds and an explicit as-of instant. Set the ceiling with `Retrieval(index, max_deadline_seconds=30)`. The default is 30 seconds. A plan above the ceiling is refused before authorization or source access. A native statement uses the remaining plan budget. PostgreSQL also honours a tighter session statement timeout. SQLite checks the deadline during virtual-machine execution. If cancellation interrupts a statement, the source method returns `unavailable` and releases zero hits. The next plan starts with a fresh budget. Ranking and external reads run before acquiring the tenant writer, using a SQLite WAL snapshot or PostgreSQL repeatable read. Publication checks the governing authority stamp. Before publishing a hit, the writer checks its current source head, access and standing. It checks each returned segment in the active projection, including its stored coordinates for vector ranking, and each cited witness. A change to a dependency allows one fresh preparation under the original plan deadline. A second change withholds the observations and records zero-hit method receipts. If the governing authority no longer permits the plan, the caller receives a denial. Unrelated decisions and index edits can commit while these snapshot rankings are in use.

PostgreSQL may report a serialization conflict while binding the tenant to a repeatable-read snapshot. The store closes that transaction. If the plan has a preparation left and time remains, it opens a fresh snapshot under the same decision. This consumes the same two-preparation allowance as a change detected during publication. A preparation that fails before publication gives the caller the ordinary policy denial and emits a redacted failure signal. The failed request adds zero decisions, audit entries, plans or results.

The writer uses a single ordinary enforcement budget, five seconds by default, including acquisition, validation, record writes and the pre-commit check. A native commit or cleanup already in progress runs to completion under the store’s cancellation shield. A stalled database can therefore extend physical lock release beyond the budget. In the three-second concurrency control the observed publication hold was 30.4 ms on SQLite and 23.7 ms on PostgreSQL 19. Ordinary governed writes completed during the native read on both.

The plan, its results, the governing decision and the audit commit together. Look up the retrieval decision in its audit record. Under ruling 36 stored plan execution omits the ordinary `eaief.policy.decided.v1` notice and writes no outbox row.

The application role can maintain PostgreSQL posting rows. A damaged posting can suppress a readable match. Every candidate still passes the tenant, head, standing, native term and access checks in the query snapshot. A successful rebuild reconstructs the terms from captured revisions and removes orphan postings in its tenant as part of the publication transaction.

## Reference relevance measurement

The first frozen S1 evaluation found 89 relevant hybrid first results across 122 questions, compared with 96 for lexical retrieval. At five results per question hybrid found 104 relevant hits on SQLite and 97 on PostgreSQL. At ten it found 107 on both, compared with 96 for lexical. The development-selected rule returned 96, 98 and 107 relevant hits on SQLite, PostgreSQL 14 and PostgreSQL 19. Ruling 42 set the shared thresholds to 89, 97 and 107 using the original results. [Protocol, observations and ruling](../development/wp-07-investigations.md#deviations-from-the-design-under-wp-07-rulings-40-and-42)
