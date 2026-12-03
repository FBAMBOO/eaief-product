# Retrieval and indexing

## Lexical queries

Construct `eaief.services.retrieval.GovernedIndex` with the application's policy enforcement service. It implements `eaief.ports.Index`. The migrated SQLite store selects candidates with FTS5. PostgreSQL uses its full-text parser and a tenant-scoped posting list. Both use the same score.

```python
query = SearchQuery(text="seal inspection", limit=5, as_of=inspection_time)
hits = await index.query(context, query)
```

Supply an explicit timezone-aware `as_of`. The query requires the ordinary `retrieval.query` permission. It uses the tenant, clearance and enabled roles established by the store. Each eligible hit carries its immutable information-object revision, captured segment locator and score. Resolve the reference to obtain the source, source locator, snapshot and access decision. A text match creates no catalogue evidence.

The query examines the source's current head, the indexed revision and the head revision in the same read transaction. Both revisions must pass the catalogue's object-read rule. A missing head, deletion or withholding excludes all revisions. The default view admits only the current revision with a lifecycle in service and a validity interval containing `as_of`. The upper bound is exclusive. `history=True` admits superseded, revoked and expired revisions with the applicable labels. A future validity start still excludes the revision. Access changes take effect before the maintenance consumer sees a notice.

Word matching uses Unicode case folding and word boundaries, splitting underscores. Search matches any distinct query word. For a word occurring `f` times in the segment, its contribution is `f / (1 + f)`. The score is the mean of these contributions over the query's distinct words, including zero for an absent word. Ties sort by object ID, revision number and segment locator. Excluded content supplies no weight or public count. With a limit of `k`, returned count is `len(hits)` and shortfall is `k - len(hits)`. An unsupported predicate raises `InvalidValue`. A vector on the lexical-only implementation raises `ConfigurationError`.

## Projection maintenance

`upsert`, `delete` and `rebuild` require the corresponding `admin.index.*` action. Upsert accepts a captured segment of an `eaief.source_document`. An omitted locator can be resolved when exactly one stored segment has that text. A supplied locator must identify the same text. The source object provides access metadata. An entry's ACL cannot enlarge the audience. Delete addresses every segment of one tenant-local revision.

The Index port's `rebuild` accepts an asynchronous iterable. It stages a new generation separately, rechecks the administrative identity and publishes the new generation under the tenant's writer lock. A competing edit or rebuild invalidates the publish attempt. A producer failure keeps the previous generation available. The WP-05 notice consumer and the command that derives rebuild input from the store are due in a later checkpoint.

## Storage and cost

Migration `0005` adds the tenant's segments and publication position. On PostgreSQL grant SELECT, INSERT, UPDATE and DELETE on `index_segments`, `index_positions` and `index_postings` to the restricted application role. All three force row-level security. The invoker-rights trigger derives postings from the native `tsvector`. Indexed equality narrows candidates before the `tsquery` recheck. SQLite's FTS5 index is external-content, addressed by the permanent integer key of the tenant-bound segment table. Use the Index port to read it.

Cost depends on the number of matching postings, the cost of joining their current heads and the word counts of eligible segments. Common words can select every segment. Scoring uses only query words and a single segment. Top-k selection uses a heap or a sort according to k. The scale test asks for one rare word among 10,000 segments and checks the native plan under the application identity. [Scale test](../../tests/perf/test_retrieval_lexical.py)

## Plugin conformance

An index author can run `eaief.ports.testing.index_kit.check_noninterference(adapter, context, cases, add_hidden)` on a disposable projection. Each `IndexCase` supplies a query and the expected ordered tuple of revision and locator pairs. Seed only readable, in-service entries. Supply a supported match and an empty control. The asynchronous `add_hidden` callback inserts excluded data into the same physical index, including data owned by another tenant. The kit repeats the original queries and compares canonical bytes for every hit field, order, returned count and shortfall. [Portable kit](../../src/eaief/ports/testing/index.py)

Checkpoint 1 exposes lexical search. The vector and fused methods, plugin kits for embedding and reranking, governed plan execution, live sources and catalogue expansion are scheduled on the same work package.

## Planner maintenance and deadlines

A rebuild stages its batches before refreshing the projection statistics and changing the published generation. A maintenance batch of 32 or more notices or segments refreshes statistics after the writes commit. An explicit upsert of at least 32 entries also refreshes them when the same entries are replayed. SQLite maintains the ordinary projection tables in its own transaction. On PostgreSQL, configure the projection owner connection as the SQLStore constructor's `projection_statistics_engine`, using the application database and schema. Only the fixed tables index_segments, index_postings and index_positions are analysed. Queries, authority checks and data changes use the restricted application connection. A missing owner or mismatched schema fails the maintenance operation. Committed projection rows remain valid and can be replayed.

Executable plans specify a positive deadline in seconds and an explicit as-of instant. A native statement uses the remaining plan budget. PostgreSQL also honours a tighter session statement timeout. SQLite checks the deadline during virtual-machine execution. If cancellation interrupts a statement, the source method returns `unavailable` and releases zero hits. The next plan starts with a fresh budget. Executing a plan records its results, the governing retrieval decision and its audit in one transaction. It requires ordinary query permission and produces zero outbox notices.

The application role can maintain PostgreSQL posting rows. A damaged posting can suppress a readable match. Every candidate still passes the tenant, head, standing, native term and access checks in the query snapshot. A successful rebuild reconstructs the terms from captured revisions and removes orphan postings in its tenant as part of the publication transaction.
