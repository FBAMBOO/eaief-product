# WP-14 investigations

## Design evidence for 229.3 and 229.45

Linux, 2026-12-22. Baseline e78014f. The paired searches below ran concurrently before design selection. These are readings of pinned source and tests. No upstream test was executed. Observations describe the starting tree or explicitly identified prior evidence. The proposed controls remain to be run after the design decision. No service change or independent verification is claimed.

### Dependencies and propagation

- Failure search `site:github.com django collector collect related_objects cascade deletion tests`
- Containment search `site:github.com django RestrictedError restricted_objects deletion tests`

A derived claim can have two parents, with a package and a delivery below it. One-hop propagation misses the delivery and visiting both branches can double-apply an effect. Expect exactly one outcome per target per cause. The starting [hook](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/services/context/invalidation.py#L62-L92) accepts source, object and evidence causes only.

Django 5.2 [collects related batches](https://github.com/django/django/blob/5.2/django/db/models/deletion.py#L307-L324) and [recurses for cascade](https://github.com/django/django/blob/5.2/django/db/models/deletion.py#L22-L31). At containment it [removes already collected targets before refusing outstanding restrictions](https://github.com/django/django/blob/5.2/django/db/models/deletion.py#L373-L394). [Indirect and diamond tests](https://github.com/django/django/blob/5.2/tests/delete/tests.py#L228-L277) refuse a branch and allow a common ancestor deletion. Foreign keys describe the graph there. Here task and cache uses need explicit edges. Collect unique targets before scheduling their different effects. Test a diamond, both depths and an unrelated branch.

### Late cache fill

- Failure search `site:github.com facebook folly cache invalidation generation OR site:github.com ben-manes caffeine invalidate during load compute cache test`
- Containment search `site:github.com redis redis-py client side caching invalidation IN_PROGRESS cache connection tests`

A fill starts before revocation and finishes afterwards. A local cache can resurrect the value. Expect a rejected late publication and a successful unchanged fill. The baseline [knowledge module](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/services/knowledge/__init__.py#L1-L1) has no fill protocol.

Caffeine v3.2.0 [checks the original value and write time inside compute](https://github.com/ben-manes/caffeine/blob/v3.2.0/caffeine/src/main/java/com/github/benmanes/caffeine/cache/BoundedLocalCache.java#L1379-L1404). Its [controlled invalidation](https://github.com/ben-manes/caffeine/blob/v3.2.0/caffeine/src/test/java/com/github/benmanes/caffeine/cache/RefreshAfterWriteTest.java#L861-L899) leaves the Caffeine key absent after the refresh. redis-py v6.2.0 [reserves a temporary entry](https://github.com/redis/redis-py/blob/v6.2.0/redis/connection.py#L912-L925), [deletes on invalidation](https://github.com/redis/redis-py/blob/v6.2.0/redis/connection.py#L1000-L1006) and [requires a surviving entry to cache the reply](https://github.com/redis/redis-py/blob/v6.2.0/redis/connection.py#L953-L973). Its [two-client test](https://github.com/redis/redis-py/blob/v6.2.0/tests/test_cache.py#L67-L86) checks replacement after mutation, not a forced overlap. Neither local mechanism orders independent engines. Use the authoritative writer at fill and at read. Force both commit orders.

Reuse [WP-09 writer ordering](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-09-investigations.md#L3-L12) and the [split-read mutant](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-09-investigations.md#L35-L43), [WP-10 reservation control](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-10-investigations.md#L184-L199) and [WP-13 blocked reprojection](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-13-investigations.md#L567-L591). A repeated address can still be invalid. A writer can admit an operation but cannot recall an external send.

### Independent promotion

- Failure search `site:github.com go-gitea gitea pull review commit id dismiss stale approvals tests`
- Containment search `site:github.com go-gitea gitea required approvals block merge self review tests`

A stale approval or the author's own vote can be counted as authority. Expect only eligible independent reviewers of this exact content and destination. The [transition validator](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/model/governance.py#L395-L408) checks the edge, with unqualified review references.

Gitea v1.24.0 [records reviewer, commit and staleness](https://github.com/go-gitea/gitea/blob/v1.24.0/models/issues/review.go#L335-L355) and [can clear staleness for a specific commit](https://github.com/go-gitea/gitea/blob/v1.24.0/models/issues/review.go#L575-L588). Its [count](https://github.com/go-gitea/gitea/blob/v1.24.0/models/issues/pull.go#L774-L797) filters official, undismissed approvals and optionally stale ones. [Merge refuses insufficient approvals](https://github.com/go-gitea/gitea/blob/v1.24.0/services/pull/merge.go#L579-L581). The [integration case](https://github.com/go-gitea/gitea/blob/v1.24.0/tests/integration/pull_merge_test.go#L859-L877) is unmerged before review and merged after a non-author approves the SHA. It does not demonstrate a self-review refusal or current eligibility. Bind mandatory digest, destination and person. Test self, changed content and disabled voter separately against a valid chain.

### Holds and externally initiated deletion

- Failure search `site:github.com minio minio object lock legal hold delete retention tests`
- Containment search `site:github.com minio minio replication delete marker version object locked retention test`

An upstream tombstone arrives while preservation is required. [Deletion checks the hold first](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/services/sources/objects.py#L220-L235) so refusal also stops ordinary-use suppression. Expect immediate disappearance and preserved held bytes. Local removal must still fail under hold.

MinIO RELEASE.2025-04-22T22-12-26Z [distinguishes marker and version identities](https://github.com/minio/minio/blob/RELEASE.2025-04-22T22-12-26Z/cmd/bucket-replication.go#L415-L426) and [passes replication state to deletion](https://github.com/minio/minio/blob/RELEASE.2025-04-22T22-12-26Z/cmd/bucket-replication.go#L555-L575). The [retention check](https://github.com/minio/minio/blob/RELEASE.2025-04-22T22-12-26Z/cmd/bucket-object-lock.go#L52-L72) distinguishes a marker from a held version. The [metadata tests](https://github.com/minio/minio/blob/RELEASE.2025-04-22T22-12-26Z/internal/bucket/object/lock/lock_test.go#L440-L476) exercise on and off only. No joint replication-under-hold control established. Reuse [WP-10 hold, expiry and erasure controls](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-10-investigations.md#L238-L255), including its Moto comparison. Split suppression from removal. Check both origins, expiry, last release and an unrelated readable object.

### Restoring a pre-deletion copy

- Failure search `site:github.com etcd-io etcd watch restore revision compact stale snapshot tests`
- Containment search `site:github.com kubernetes client-go reflector watch expired relist replace deleted tests`

A disconnected copy misses a delete. Expect survivors to return and absent keys to stay absent. The [legacy restore](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L176-L202) checks live eligibility on both sides but has no shared notice cursor.

etcd v3.6.0 [bumps the latest revision and marks compaction](https://github.com/etcd-io/etcd/blob/v3.6.0/etcdutl/snapshot/v3_snapshot.go#L371-L393) on [configured restore](https://github.com/etcd-io/etcd/blob/v3.6.0/etcdutl/snapshot/v3_snapshot.go#L318-L322). Its [watch test](https://github.com/etcd-io/etcd/blob/v3.6.0/tests/e2e/ctl_v3_snapshot_test.go#L391-L416) rejects stale watches and receives a fresh write. A bumped counter cannot reconstruct lost tombstones. Kubernetes client-go v0.32.0 [compares incoming, queued and known keys](https://github.com/kubernetes/client-go/blob/v0.32.0/tools/cache/delta_fifo.go#L636-L707). Its [relist test](https://github.com/kubernetes/client-go/blob/v0.32.0/tools/cache/delta_fifo_test.go#L542-L566) expects a surviving sync, a prior deletion and a missed deletion marker. Absence means deletion only with a complete authoritative list. Stage offline, replay and reconcile against live authority before switching. Test an old backup, a newer survivor and a gap.

### Observation output after erasure, issue 63

- Failure search `site:github.com matrix-org synapse redact event content prune event test`
- Containment search `site:github.com matrix-org synapse get event redacted cache tests`

Prior observation in #63 on both stores was a readable 94-byte answer after erasure despite unavailable input. The [current observation reader](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/adapters/models/_access.py#L103-L130) checks classification and returns the observation without checking the package. Expect no output for any reader after erasure and exact unchanged output for an intact package.

Synapse v1.98.0 [constructs a pruned event with a reason](https://github.com/matrix-org/synapse/blob/v1.98.0/synapse/storage/databases/main/events_worker.py#L1570-L1580), [keeps both representations](https://github.com/matrix-org/synapse/blob/v1.98.0/synapse/storage/databases/main/events_worker.py#L1400-L1414) and [can block or substitute on read](https://github.com/matrix-org/synapse/blob/v1.98.0/synapse/storage/databases/main/events_worker.py#L695-L702). The [before and after test](https://github.com/matrix-org/synapse/blob/v1.98.0/tests/storage/test_redaction.py#L136-L174) preserves identity with empty content. This is no proof of physical deletion. Require a package check across readers, separate observation, raw and delivered outcomes, and independently inspect stored bytes under and after hold. Reuse [WP-10 surviving commitments](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/docs/development/wp-10-investigations.md#L238-L246).

### Behavioural reference only

| Behaviour at the baseline | Disposition and reason |
| --- | --- |
| [Feedback and transition with proof](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/__init__.py#L198-L238) | Change immediate feedback promotion to configured proposal. Keep proof revalidation and the expected revision check. Replace the tenant epoch as authority with ordered notices and exact current state so unrelated records survive. |
| [Distinct author, verifier and approver](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/__init__.py#L180-L189) and [read](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/__init__.py#L240-L252) | Keep independent people and live scope checks. Move exclusions and additional publisher requirements to policy. |
| [Cache and disclosures](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L57-L74) | Keep ordered publication and receipts. Drop standalone consumer databases in favour of indexed use records in the same store. |
| [Read for task and recheck](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L104-L129) | Keep both. Recheck on every subsequent action including resume to cover suspensions. |
| [Impact and invalidate](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L131-L174) | Keep pending and cleared outcomes. Change configured consumer enumeration to actual recorded transitive uses. Separate revocation from byte removal for holds. |
| [Restore](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L176-L202) | Keep validation of backup and live rows, add ordered replay for missed changes. |
| [Hold, inspect and release](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/legacy/src/eaief/knowledge/invalidation/__init__.py#L204-L242) | Keep controlled preservation, inspection and logged release. Drop the separate vault protocol. Protect the support chain in the same writer and respect overlapping holds. |

The future independent run must compare an untouched baseline, a failing or mutated path, a valid neighbour and a restored control on both stores. Read the persisted effects against an independent key. Keep original failures and raw outputs apart from public results.

## Pre-implementation probes for 229.46(1)

### Wire compatibility

Regenerated the baseline bundle in memory and checked equality with the tracked v3 JSON. Built scratch Pydantic shapes inheriting the existing command and revision types, extracted the proposed optional properties and merged definitions into a copy. Each of the following changes alone and the combination returned `compatible` from [the published checker](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/model/contracts.py#L235-L274).

- Each of series, scope, knowledge_class, valid_from and valid_until on KnowledgeItem and ProposeKnowledge, plus KnowledgeItem.content_digest and ProposeKnowledge.dependencies.
- SubmitFeedback.category, ContextItem.knowledge, Hold.released_at, Hold.released_by, Hold.release_reason, the Hold description and InvalidationNotice.effects.
- New definitions InvalidationEffect, KnowledgeReview, KnowledgeFlag, KnowledgeDeletion, LearnRecord, RecordKnowledgeReview, RejectKnowledge, QuarantineKnowledge, DeleteKnowledge, SupersedeKnowledge (a pre-ruling probe only: ruling 231.6 replaced it with `PublishKnowledge.replaces`, and no contract, code or test defines it), PlaceHold, ReleaseHold, CloseKnowledgeFlag and DeleteSourceObject.

The candidate passed Draft 2020-12 schema checking. A first auxiliary reference walk assumed one root and incorrectly reported Condition missing. The [nested definition](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/contracts/v3/eaief.v3.schema.json#L12352-L12359) belongs to the [dependency resource](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/contracts/v3/eaief.v3.schema.json#L12556-L12561). Checking local definitions at each resource boundary passed. Making category required, removing quarantined and removing an Event alternative each returned `breaking`. No edge, generated file or service was changed. Old wire round trips and model validation still require implementation tests.

### Standalone plan checks

Each proposed table had 12,288 synthetic rows across two tenants, followed by ANALYZE and 19 populated reads with LIMIT 16 per engine. SQLite 3.54.1 used EXPLAIN QUERY PLAN. PostgreSQL 14.25 and 19.0 used EXPLAIN (COSTS OFF) as a restricted reader with forced tenant policies and a transaction-bound tenant lookup. The same statements also returned rows. No scan preference was forced. Every key below starts with tenant. P and numbered indexes are the primary key and the additional indexes in declaration order in the design note. SQLite used SEARCH in every case. PostgreSQL used Index Scan except where indicated.

| Table | Equality prefix or range in addition to tenant | Index and exceptions |
| --- | --- | --- |
| k_active | scope_id, series | P |
| k_edge | parent kind, ID, revision for knowledge and the same plus child kind for evidence and information, then child kind, ID, revision in reverse | P three times and 1 in reverse, covering on SQLite and index only on PostgreSQL |
| k_cover | kind, ident, live / live, expiry at or before cutoff / hid | P / 1 (PostgreSQL bitmap index and heap, then sort) / 2 |
| k_notice | done = 0 ordered by seq / seq | 1 / P |
| k_effect | kind, ident, rev, pending / seq, pending | 1 / 2 |
| k_review | item, body, dest | P, covering and index only |
| k_flag | kind, ident, rev / opened | P / 1 |
| k_learn | done = 0 | 1, covering and index only |
| k_copy | owner, addr | P |
| k_stop | kind, ident, rev | P |
| k_inbox | kind, ident, rev | P, covering and index only |

These are plan observations on scratch relations. The migration, real isolation controls, refusal cases, populated upgrade and application queries remain unverified.

## Checkpoint 1 observations

Ruling 231.6 replaced the preliminary supersession command with the optional
`PublishKnowledge.replaces`. The preflight returned `compatible`. On the generated
export all 33 individual changes and the union returned `compatible`. Making the
category required on the wire, deleting the quarantine state and dropping an event
alternative each returned `breaking`. All eight old canonical examples came from the
application at e78014f. The category remains optional on the wire and is required
at admission. The original content address is recomputed independently on every
embedded S1, S2 and S4 model call.

The 0012 writer populated SQLite and PostgreSQL 19 with six revision wires including
a hold. After 0013 the application role read the six identical wires, located the
hold and retired its projection. The separate application plan test captured SQL
from the port calls on 1,024 filler rows per table. Both databases used indexes
for the publication slot, children by knowledge, evidence and object revision,
effective holds and ordered pending notices. PostgreSQL used no sequential scan
and SQLite used no table scan. An extra preservation table keeps exact segment
bytes when a tombstone arrives during a hold. Serving segments are suppressed
immediately. The last covering release or expiry clears the preserved bytes.
The original objects stay immutable under 231.5.

### Strict collection typing

- Failure search `site:github.com/python/mypy "Need type annotation for" empty list inference partial types`
- Containment search `site:github.com/python/mypy tests empty list "var-annotated" annotated list pass`

Raw result from the first strict run was four errors. Two empty accumulators
had no definite element type. Two inferred nested lists were too narrow for
mutable JSON values. The expected result was a checked column vector, a byte
vector and two JSON arrays, with incompatible entries still rejected.

In mypy v1.16.1 the [partial inference branch](https://github.com/python/mypy/blob/v1.16.1/mypy/checker.py#L4287-L4308)
and [empty-list fixture](https://github.com/python/mypy/blob/v1.16.1/test-data/unit/check-expressions.test#L1940-L1943)
show when an initializer needs help. The [dictionary diagnostic](https://github.com/python/mypy/blob/v1.16.1/mypy/messages.py#L724-L739)
and [typed good and bad entries](https://github.com/python/mypy/blob/v1.16.1/test-data/unit/check-expressions.test#L1658-L1665)
distinguish the valid assignment from a mismatched one. Adopted explicit types at
the four construction sites. No suppression. The same strict command passed all
309 source files. These are static controls. The populated-store and promotion
checks exercise the delivered values.

### Synthetic reviewer setup

- Failure search `site:github.com/pydantic/pydantic SecretStr constructor get_secret_value types.py`
- Containment search `site:github.com/pydantic/pydantic test_types SecretStr repr test string validation`

The initial fixture passed a preparation object to authentication. Expected
a live reviewer, observed one setup error after 11 passing contract checks.
The service returned its uniform authentication failure. No vote was delivered.
Pydantic v2.11.7 [reads the wrapped value](https://github.com/pydantic/pydantic/blob/v2.11.7/pydantic/types.py#L1541-L1551)
and [tests display and retrieval separately](https://github.com/pydantic/pydantic/blob/v2.11.7/tests/test_types.py#L4355-L4375).
This has no one-time handoff mechanism. Use the existing
[caller transfer](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/services/admin/keys.py#L51-L66)
and [valid and refused identity controls](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/tests/security/test_policy_identity.py#L94-L144).
The corrected fixture authenticated all four actors. The first eight ordering
cases passed across both stores, including refusal of the agent vote and acceptance
of the eligible human vote. Product authentication was unchanged.

### Proof envelope

- Failure search `site:github.com/pydantic/pydantic AliasPath nested data extract fields`
- Containment search `site:github.com/pydantic/pydantic AliasPath test validation alias missing nested fields tests`

The first read looked for the claim at the top level. The
[certificate writer](https://github.com/FBAMBOO/eaief-product/blob/e78014f78b2a7e00c3e87bb832bf5826bcf1e14f/src/eaief/services/verification/certificates.py#L92-L107)
places it under inputs. The original two-case test refused the mismatched claim as
expected but also raised InvalidValue on the matching one, so neither led to
verification. Pydantic v2.11.7 [walks an explicit path](https://github.com/pydantic/pydantic/blob/v2.11.7/pydantic/aliases.py#L39-L54)
and [tests a valid path and an incompatible container](https://github.com/pydantic/pydantic/blob/v2.11.7/tests/test_aliases.py#L597-L600).
Path extraction alone does not establish provenance. The adopted check reads the
nested claim and binds the envelope result and parameters to the actual stored
result and procedure. The repeated pair in
`test_review_reads_actual_certificate_envelope_and_result` refused the different
claim and promoted the matching one on both stores. The upstream examples above
were read as source and tests. They were not executed.

### Default policy example

The adjacent `knowledge-policy.json` is an English synthetic composition input.
Each vote names an exact destination. The default verifier differs from the author
and the approver differs from both. High-risk publication requires a fourth person.
Only enabled people with the configured roles, a stored human designation and
current permission can vote. The ordinary default permits a publisher to have
participated earlier. Both supplied classes flag a successor review on supersession.
Missing supersession configuration falls back to quarantine. The configuration
contains no automatic learning permission.

## Checkpoint 2 observations

### Current reviewers and prior promotions (236.5, 236.6)

Trigger: A and B approve verification at quorum one, then A loses roles, is
disabled or loses `knowledge.review` under the policy bundle. Expected: B alone
satisfies quorum, a lapsed denial no longer vetoes, and the refusal names the
stage. Observed at ee059b1: A's lapsed review refused the whole promotion with
"Review denied, expired or unbound." The research recorded for this failure
(Gitea v1.24.0 review submission, approval counts and dismissal tests; Django 5.2
identity change for the workflow recheck) was reused. The adopted counting takes
each person's latest review per stage, disregards a person who is not eligible now,
counts only eligible approvals toward quorum, lets the latest eligible denial
refuse, requires the promoter's own approval and checks a past promoter against
the reviews as recorded. The audit of a promotion or refusal lists the disregarded
reviews. A reviewer recheck is built as a plain request context, so a workflow
continuation's run and coordinator attributes stay with the promotion.

`tests/integration/test_knowledge_reviews.py` failed 10 cases at ee059b1 on SQLite,
PostgreSQL 14 and PostgreSQL 19 and passes with the change on all three. The
controls that already passed at ee059b1 were each run under the reviewer's fault:
R3 (policy recheck removed), R5 (promoter approval), R8b (certificate premises),
S2 (storage tenant check), S3 (end of hold) and H3 (maintenance expiry) each turn
their test red on all three stores, as does the continuation fault that keeps the
continuation type for a reviewer recheck.

### Lost support is refused as missing, not as quorum

Trigger: an item reaches accepted, its only source object is then deleted, and the
publisher promotes it. Expected: "Evidence is no longer available." with nothing
disregarded. Observed with the first draft of the counting change: each earlier
voter's own availability check raised MissingRecord, every vote was disregarded,
and the refusal read "Review quorum not met at verified."

- Failure search `site:github.com go-gitea gitea CheckPullMergeable head branch does not exist before HasEnoughApprovals test`
- Containment search `site:github.com gerrit submit requirement evaluate change not found before approvals label vote test`

Gitea v1.24.0 [checks that the head branch still exists](https://github.com/go-gitea/gitea/blob/v1.24.0/services/automerge/automerge.go#L251-L259)
before it [runs the merge check](https://github.com/go-gitea/gitea/blob/v1.24.0/services/automerge/automerge.go#L291)
whose [branch protection step](https://github.com/go-gitea/gitea/blob/v1.24.0/services/pull/check.go#L170-L173)
[counts approvals](https://github.com/go-gitea/gitea/blob/v1.24.0/services/pull/merge.go#L579-L581). The state of the object is settled before any vote is counted.
Gitea logs and skips there rather than returning a typed refusal, so only the
ordering was taken. The Gerrit search returned documentation of submit requirement
expressions and no implementation of this ordering. The adopted change evaluates
the content commitment under the promoter's own view before counting votes; a
MissingRecord raised for one voter afterwards means only that voter cannot see the
support. `test_lost_support_is_refused_as_missing_not_as_quorum` fails without the
check and passes with it on all three stores. The existing tombstone control in
`test_knowledge_ordering.py` passes unchanged.


### Deleted revisions through earlier snapshots (ruling 239, #105)

Trigger: a source with two files is ingested (snapshot 1), and one file is then
removed at the source and ingested again (tombstone), or deleted by request.
Expected (239.3): the snapshot fetch, the page of records and the historical
registration no longer return the withdrawn revision through snapshot 1, while
the sibling, another object with the same bytes and a later admitted revision
through its own snapshot stay readable. Observed before the change on SQLite,
PostgreSQL 14 and PostgreSQL 19: all three reads returned the withdrawn content.
The same reads after quarantine also returned the withheld content (239.5).

Reused research for the same failure: the MinIO RELEASE.2025-04-22T22-12-26Z
version and delete-marker reads and the Synapse v1.98.0 delivery filter recorded
for checkpoint 1 above and in the cp2 decision record. Neither binds a locator to
a snapshot chain. Two further searches covered the uncovered stage, ordering a
captured revision against later withdrawals:

- Failure search `site:github.com lakeFS read object at commit after hard delete garbage collection test`
- Containment search `site:github.com delta lake time travel deleted file vacuum read older version test FileNotFoundException`

Both returned documentation rather than code. lakeFS documents that a commit
which still lists a hard-deleted object answers a read of that object with
410 Gone while keeping the commit metadata: suppression by object at read,
with history intact. No source or test was located, so only the stated
behaviour was taken. Delta Lake makes an older version unreadable by
removing its files, which 231.5 excludes here.

Adopted: `reachable` in `services/sources/objects.py` decides by object and
revision. A raw revision followed by a withdrawal (tombstone, deletion by
request or quarantine) is unreachable. A snapshot's content for a locator is the
latest raw revision captured at or before it, found by walking the source's
linear header chain back to the nearest snapshot that admitted a revision. A
registration is readable from the source revision that admitted the live
revision. Locators with no withdrawal in their history skip the walk. `Sources.fetch` checks before the
read and again after the connector or archive call on both branches;
`Sources.discover` leaves suppressed records out after the call; `Sources.read`
leaves withdrawn memory inputs out. A current-flag test alone would reopen
snapshot 1 after a readmission, and a digest test would hide the twin.
`tests/integration/test_source_deletion_reach.py` fails with the guard removed,
and with only the delivery check removed, on all three stores, except the
never-deleted control, which passes either way by design.
`test_incremental_objects_resolve_to_original_bytes_and_permit` asserted the old
behaviour for deleted files and now expects the refusal for them only.

### A quarantined capture after a later clean one (ruling 251.2, finding Q1)

Trigger: a locator is accepted at snapshot s1, its capture at s2 is quarantined
and not released, and a clean capture is accepted at s3. Expected: the bytes
captured at s2 stay withheld from every ordinary read until s2 is released.
Observed at `da8fca0` on SQLite, PostgreSQL 14 and PostgreSQL 19: the
quarantine record says `released=False`, while the fetch at s2, the page of s2
and the registration of that source revision return the bytes.

Cause, at the point of failure: since a quarantine stopped counting as a
deletion (245.4.1), `reachable` decided by the head's flags and the recorded
deletions. The clean capture clears the flags. The walk from s2 then finds no
accepted revision at s2, steps to s1 and answers for the content of s1, while
the read returns the archive entry of s2. Nothing asked for the quarantine
record of a snapshot on the way.

Reused research: the ruling 239 entry above. It covers the walk to the capture
that decides a snapshot, and suppression at the read with the history intact.
It does not cover a capture met on the walk that was refused at intake and never
became a revision. Two further searches covered that stage:

- Failure search `github source test read older snapshot version quarantined
  object still blocked after newer clean version uploaded versioned object
  storage scan status tag`. No project with this case was found; the results
  were product documentation and scanning guides.
- Containment search `registry pull by digest of previous manifest quarantined
  tag newer clean push per artifact release test source code`. Read
  ismoilovdevml/hangar pull request 24, merged as `bcdd62d` (Apache-2.0):
  [`buildQuarantineView`](https://github.com/ismoilovdevml/hangar/blob/bcdd62d366aaeb5d81cd790a179b89c53d3a68c4/internal/formats/docker/quarantine.go#L129-L243) and
  [`TestQuarantineByDigestAndBlobs`](https://github.com/ismoilovdevml/hangar/blob/bcdd62d366aaeb5d81cd790a179b89c53d3a68c4/internal/formats/docker/quarantine_test.go#L129-L195). Content addressed by
  digest is blocked while a quarantined tag reaches it and no clean tag does,
  whatever newer tag exists, and the release of that tag serves it again.
  Taken: the decision is made from the quarantine record of the capture asked
  for, never from the state of the newest one, and it is made in one place for
  every way to address the content. Not taken: a clean tag on the same digest
  lifts the block there. Here an acceptance of the same bytes at another
  snapshot does not release the earlier capture, because the release is an
  administrative act on one record. Its cached view was not taken either.

Adopted: the walk in `services/sources/objects.py` reads the quarantine record
at every snapshot before it accepts that snapshot's revision, and refuses at an
unreleased one. It also refuses a record that does not name the locator. A later
snapshot with the bytes unchanged has no record of its own and is refused
through the one it passes. A registration has no snapshot, and a state change
registers the same inputs again without a capture, so it is decided by the
nearest captures on both sides that hold its own value. Discarded: the first
capture after a registration alone (it misses a state change after the
quarantined capture), the last one before it alone (it misses a registration
made before the capture), and a comparison of bytes over the whole history (it
withholds a registration whose equal bytes were accepted later).

`test_source_deletion_reach.py` keeps raw and delivered apart: the unreleased
record and stored bytes against the three reads. The positive control releases
s2 and reads its bytes, and s1 and s3 are served throughout. One fault per read,
and one per part of the rule, fails the tests on the three stores. The module
also holds the missing guards of deleted content: a head without recorded
deletions (A3), a quarantine with its release (A6) and a type migration (A8).

Limits. A locator whose first capture is quarantined has no withdrawal in its
history, is decided before the walk and stays with issue 107. A snapshot
captured through `Sources.snapshot` and never ingested has no quarantine record:
if the same bytes are quarantined at a later snapshot and a clean capture
follows, the earlier snapshot still returns them. So does a registration of the
same bytes that was never captured.

### Refused deletion replay and local deletion at a live source (236.7 items 2 and 3)

Both behaviours were accepted as built; no defect was investigated and no
search was run. The tests pin them.

Item 2. Trigger: a source deletion refused under a legal hold, the hold
released, then the same command replayed by request identifier and by
idempotency key. Expected and observed: the original refusal both times, one
refusal audit entry, no object revision, and a new command deletes. A command
under the same request identifier with a different idempotency key is a
conflict, because the key is part of the command digest. With refusal receipts
no longer stored, the replay deletes and
`test_replayed_refusal_stays_refused_after_release_and_a_new_command_deletes`
fails on SQLite, PostgreSQL 14 and PostgreSQL 19.

Item 3. Trigger: a deletion by request while the file is still at the source,
followed by captures in which the file is unchanged, changed, or gone and back.
Expected and observed: unchanged stays withdrawn with no new revision; changed
or returned admits revision 3, read through its own snapshot; snapshot 1 and
the first registration stay unreachable; the archived bytes stay. The behaviour
rests on the capture difference: a connector that reported every entry on each
capture would readmit the unchanged file. Making the difference report all
entries fails all three cases of `test_local_deletion_while_the_file_stays_at_its_source`,
and refusing every readmission of a deleted locator fails the changed and
returned cases, on all three stores.

### Preservation worker for hold expiry (236.7 item 1)

`HoldExpiry` in `services/knowledge/preservation.py` calls `Holds.expire` for
each configured tenant under that tenant's maintenance context, page by page
under a fresh request identifier each time, until nothing is due. It then waits
`interval_seconds` from `ExpirySettings`, which is validated configuration data.
A context whose principal is not the one `Holds` was configured with is refused
when the worker is built. A failed pass is reported per tenant and retried on
the next interval. Each page is one transaction, so a killed worker loses at
most an uncommitted page, and a second worker on the same store picks up only
what is still due.

Defect found during the work. Trigger: closing the first version of the worker
while a pass was inside a SQLite transaction. Expected: the worker stops and the
test finishes. Observed: once in a clean run, teardown waited on the closing
SQLite connection (`aiosqlite` close pending, its thread gone) until the stall
diagnostics stopped the run. At the point of failure, the first version's
`close` cancelled the whole serving scope, including a pass in progress. At the
point of containment, `close` now wakes the pause between passes, lets the
current pass commit and cuts it off only at `close_seconds`.
`test_close_lets_the_pass_in_progress_commit` fails on all three stores when
the old cancellation is restored. The same teardown wait appears when a test
deliberately cancels a pass that never ends on SQLite. Nothing in this package
cancels a store operation in a clean run, so the wait is reported rather than
changed here.

Searches (2026-12-22):
- Failure point: `site:github.com anyio periodic worker graceful shutdown cancel
  only the sleep not the running iteration`. It returned AnyIO's documentation on
  scopes and shielding, and two small projects that are not pinned here and
  therefore not cited. The design follows the in-repository precedent
  `Tasks.close`: a deadline, then the end.
- Containment point: `site:github.com aiosqlite close hangs after task cancelled
  during transaction thread`. [sqlx #2057](https://github.com/launchbadge/sqlx/issues/2057) (a cancelled begin leaves the
  connection's transaction state wrong) and [encode/databases #554](https://github.com/encode/databases/issues/554) (wait for an
  open transaction before shutting down) describe the same class. No aiosqlite
  issue for this exact symptom turned up. It is not adopted here beyond avoiding
  the cancellation.

Fault trials (each red on SQLite, PostgreSQL 14 and PostgreSQL 19): reuse one
request identifier (receipts answer for later pages; five tests fail or stall
under their bound), a single pass with no loop, no draining after the first
page, no per-tenant error handling, and cancel-on-close.

Second defect, in the worker's first commit. Trigger: the contract test
`test_effect_methods_belong_to_execution`. Expected: no cancellation call outside
the execution services. Observed: `close` cancelled the pause scope and the
serving scope by hand. The pause is now a wait on a wake event under
`move_on_after(interval_seconds)`, and `close` narrows the serving scope's
deadline to `close_seconds` instead of cancelling it. The contract test passes
unchanged. Two tests pin the behaviour the cancellation calls used to give:
`test_close_wakes_a_worker_waiting_out_its_interval` (an interval of 600 s still closes
promptly) and `test_a_pass_that_outlasts_the_close_deadline_is_cut_off_and_reported` (a stuck pass ends
with `OperationTimeout` and the hold stays). Each is red on SQLite, PostgreSQL
14 and PostgreSQL 19 when its part of `close` is removed, as is cutting off a
pass that would otherwise commit.

### Derived knowledge and lost footing (229.33, 229.34, ruling 231.4)

`Propagation` in `services/knowledge/propagation.py` applies what a stop's notice
names. The stop itself, its notice and the refusal of every later use commit in
the transaction that changes the state (item D). The pass works under each
tenant's configured principal, one target per transaction: the effect, its
audit entry and the notice's progress commit together.

- Revocation, quarantine or deletion of a parent quarantines every live child,
  whatever its class. The child's own transition issues its own notice at a
  later position, so the same pass reaches the next level. The walk is breadth
  first through notice positions.
- Supersession reads the child's class. Under `on_supersession: flag` the child
  stays active and gets an open `KnowledgeFlag`; it is served only while its
  own evidence still passes, and the superseded parent does not stop it. Under
  `quarantine`, or for a class the rules do not name, the child is quarantined.
  Nothing is rebound to the successor.
- A target that is already stopped is marked done without a change. That is
  the visited set, and it ends a cycle that corrupted data might hold.
- `derivation_depth` (default 8) is data in `KnowledgeRules` and the policy
  document. It is checked when an item is proposed: a deeper chain or a cycle
  among the named dependencies is refused. The pass itself has no depth limit,
  so lowering the bound later truncates nothing.
- Lost footing. When source or catalogue invalidation retracts an evidence
  record, information record or source object that knowledge rests on, it
  records a durable stop in `knowledge_stops`, once per cause, in the same
  transaction. From then on, a use of any item resting on it is refused as
  missing support. The pass reads the stops after a cursor held in security
  state and quarantines each live item resting on the cause, with a reason
  naming it; that quarantine notifies what rests on those items in turn.

Costs:
- A flagged child of a superseded parent is refused until the pass has written
  its flag, because the outstanding notice blocks use (design note: use is
  allowed only once no blocking notice remains). The gap is one pass interval.
- Each use checks the footing stops of its slot and dependencies, which costs
  one indexed join per use. The pass scans stops by sequence, which has no
  separate index; the cursor keeps each scan short.
- Notices whose remaining effects name tasks, deliveries or packages are read
  again on every pass until their handlers land (229.29, 229.31, 229.32).
- The design note's protection against unsafe configuration reductions (for
  example a lowered depth bound or a class switched from quarantine to flag
  while children exist) is not part of this checkpoint.

Tests (`tests/integration/test_knowledge_derived.py`, SQLite, PostgreSQL 14 and
19, each under the 60 s default with coverage; the slowest is 22.6 s): revocation
over three levels with one notice per level; supersession under flag and under
quarantine; a class the rules do not name; a cycle written directly into the
edges; the depth bound; an erased source object; a revoked source; and
unreadable evidence, refused at once and quarantined by the pass. Ten faults are
red on all three stores: no quarantine of a child, flag applied as invalidate,
flag not written, an unnamed class flagged, no visited set, no depth check, a
superseded parent refused under flag, a footing stop not recorded, not checked
at use, and not quarantined by the pass.

Searches (2026-12-22):
- Failure point: `github data lineage downstream propagation quarantine derived
  datasets when upstream revoked cycle detection max depth implementation`.
  DataHub and Datadog impact analysis only give depth-limited queries. The
  `antigen` crate 0.6.0 ([`detect_lineage_failures`](https://github.com/antigen-rs/antigen/blob/8b2e0402c9c03b0f8e66820af44c270936b17f0d/antigen/src/scan/lineage.rs#L108-L247))
  uses iterative DFS with
  white, grey and black marks and a hard `max_depth`, and reports one failure
  per cycle and per chain that is too deep instead of truncating. Adopted for
  the check at proposal: reject a cycle or an over-deep chain, report it, and
  never cut silently. Its limit is that it is a static scan with no revocation
  or state change.
- Containment point: `github outbox durable cursor apply invalidation per item
  transaction idempotent "dead letter" stale upstream mark downstream stale`.
  Transactional outbox libraries (stable event identifiers, at-least-once
  delivery, idempotent consumers, per-job retry). The notice and stop tables
  serve as the outbox; each target's effect commits with its progress, so a
  repeated delivery finds it done. The spicedb read-after-write reading from
  item C is reused for the refusal at use. Neither provides class-dependent
  flag or quarantine semantics, which follow ruling 231.4.

### Restart of the propagation pass (229.35)

`tests/integration/test_knowledge_restart.py` runs the pass in a child process
with its own engine (`tests/knowledge/propagation_worker.py`) and kills it with
SIGKILL at a named point:

- inside a target's transaction, after its quarantine is written and before
  the commit;
- between two targets, after the first one committed;
- inside the footing transaction, after two of its three quarantines.

After each kill the test reads the raw record and the delivered result
separately. The raw record holds only what committed: one target done with its
notice's progress, the other still pending, or for the footing nothing moved
and the cursor unchanged. Delivery already refuses the derived item, or the item
that lost its footing, whatever its raw state. A fresh pass with a new policy
engine, carrying nothing from the killed process, then finishes the work.

For notices, the test builds a second identical graph in the same store and
runs an uninterrupted pass over it in the same child-process harness. The two
outcomes must be equal. Each item, named by its role, is compared on its state,
its stopping transitions and their reasons, its notices with effects and
statuses, its flags, and the audit entries naming it. A further pass changes
nothing. Every lost-footing cause here is the case's one evidence record, so the
footing case is run once uninterrupted and once killed, and both must end in the
same recorded outcome.

Timings on SQLite, PostgreSQL 14 and PostgreSQL 19, with coverage under the 60 s
default: 29.3, 29.5 and 25.2 s at most.

Faults:
- The notice's progress committed in its own transaction before the effect.
- The footing cursor committed before the quarantines.

Each is red on all three stores, and still red with the raw-state checks
removed. The restarted pass then finds less work than the uninterrupted one,
and the comparison fails.

Searches: the outbox research for item F covers this stage. Its consumers
commit the effect and the consumption marker together, the technique used
here. The kill harness follows the expiry worker's (236.7 item 1).

### A stopped item invalidates its context packages (229.29)

Trigger: a task's context package carries an item built from a published
knowledge item, and that item is then revoked or superseded. Expected: the
package is invalid for every later read, with the existing reason, and the
model call on it is refused. Observed on the starting tree: the invalidation
hook accepted only source, object and evidence causes, and no package recorded
the knowledge item it carried, so nothing reached the package.

Change:
- A package records the knowledge item of each of its items as a dependency,
  keyed by the item and not by its revision, so a stop on any later revision
  reaches it.
- The hook accepts a knowledge cause with the existing reasons. A revocation
  gives `revoked`, a supersession `superseded` and a quarantine `withdrawn`.
- The stop invalidates the packages in its own transaction and names them on
  its notice with status `done`; the notice pass has nothing left to do for
  them. Tasks and derived items stay `pending` for that pass.
- The lost-footing record applies only to evidence, object and source causes.
  A stopped knowledge item reaches the items derived from it through its
  notice (229.33).

No path yet puts a knowledge item into a package. The configured selectors of
229.25 have no field in the task profile or the contract. The test therefore
stands in for the selector: after a recorded `knowledge.use`, it binds the
evidence item of the package to the exact knowledge revision, as 229.25
describes. A package projected before the use carries no knowledge and is the
control.

`tests/integration/test_knowledge_context.py`, for revocation and supersession:
- Raw: the invalidation mark with its reason and cause, one
  `eaief.context.invalidated.v1` event naming the package, no mark on the
  control, and the package listed `done` on the notice.
- Delivered: reopening shows the package invalidated with its items unchanged,
  and the model call is refused before any connection. On revocation the
  control package still reaches the model.

Timings with coverage under the 60 s default: SQLite 25.9 s, PostgreSQL 14
20.6 s, PostgreSQL 19 19.7 s at most.

Faults:
- The package does not record its knowledge item.
- The stop names the packages but does not invalidate them.
- The packages stay `pending` on the notice.

Each is red on all three stores. The first two stay red with the raw-state
checks removed.

Searches: reused. The design-evidence entry "Dependencies and propagation"
covers the failure point, the hook that accepted no knowledge cause. "Late
cache fill" and the WP-10 reservation control cover the containment point, the
writer refusing an invalidated package at the model reservation. That
mechanism is reused unchanged.

### Open tasks are re-evaluated after a stop (229.31)

Trigger: a task that is not final has recorded `knowledge.use` of an item,
and the item is then quarantined, revoked or superseded. Expected: before the
task's next model call, tool call or delivery it returns to RUN-05 over
published task edges, on a new iteration, and no effect runs on the stopped
item; a final task is not reopened. Observed on the starting tree: the stop's
notice named the task, but the effect stayed `pending` and nothing read it.
The task went on to its model call and delivery.

Change:
- The pending effect on the notice is the task's mark; no second record is
  kept. It is written with the stop, before any effect worker runs.
- Every stage after RUN-05 that can lead to a model call, a tool call or a
  delivery (RUN-08, 11, 12, 13, 14, 15, 18, 19) checks the mark first. If it
  is set, the stage publishes only the way back to RUN-05.
- The way back depends on the state (174.7 stands, no new state or edge):
  - `enriching` and `retry_wait` start a new iteration with no task move;
  - `scoped`, `waiting_human`, `blocked`, `planning`, `awaiting_approval` and
    `validating` take their published edge to `enriching`;
  - `executing` has no edge back. The submission refuses, the stage records
    the refusal as `validating`, and RUN-17 returns the task from there;
  - `reconciling` settles first; `cancel_requested` finishes cancelling;
    `received` has run no stage that can use knowledge;
  - final states are never reopened.
- RUN-05 closes the marks issued before it started, in the transaction that
  publishes it. A notice issued while RUN-05 runs stays pending and returns
  the task again.
- A new iteration without a task move still advances the iteration epoch.
  The epoch is now one past the previous epoch when the task revision has not
  moved, so a second return never resolves the earlier iteration's
  checkpoints.
- A stop committed after a stage's check is held at the effect itself. The
  model reservation, the action submission, the delivery release and the
  review release each refuse in their own transaction while the mark is set.
  The refusal is a storage conflict, so the stage leaves no checkpoint and is
  retried once its lease lapses.
- The notice pass records a task's effect `done` once RUN-05 has closed it,
  or at once when the task is final. A target with no task record stays
  `pending`.

`tests/integration/test_knowledge_tasks.py`:
- A quarantine lands as RUN-13 starts and the worker dies before the
  checkpoint. A new engine resumes the task after the lease lapses.
  - Raw: no RUN-13 checkpoint, the mark stored, no model call.
  - Delivered: RUN-13 publishes only the return to RUN-05, on a new iteration,
    with the task still `enriching` (no self-edge). A revocation landing as
    RUN-08 starts returns it once more, again on a new iteration. Both effects
    close, and no model call was made.
- On the verification-delivery scene, the stop lands after a model call.
  - Raw: the next call and the release are both refused, and no delivery is
    written.
  - Delivered: once the mark is closed, as RUN-05 would close it, the call
    goes through and the release delivers.
- A cancelled task is stopped on. It stays cancelled, running it changes
  nothing, and the pass closes its effect.

`tests/unit/test_task_knowledge.py` checks the answer for each of the 17 task
states against the published machine, and the routed stages.

The 229.29 test's positive control used the same task. It now first checks
that the task's next call is held, and then closes the mark before the control
call (changed test, 229.47).

Timings with coverage under the 60 s default, longest test:
- SQLite: 30.3 to 32.9 s over four runs.
- PostgreSQL 14: 32.8 s.
- PostgreSQL 19: 29.9 s.

Faults, each red on all three stores:
- No return to RUN-05.
- RUN-05 does not close the mark.
- No guard at the model call.
- No guard at the release.
- The epoch is the task revision only.
- The pass skips tasks.
- The pass ignores final states.

Not covered by a test: the guards at action submission and review release,
and the `executing` route through RUN-17. Each would need the action or review
pipeline past the 60 s limit.

Searches, run in parallel:
- Failure point. Terms: "github durable workflow engine re-run step when
  upstream input invalidated replay new iteration checkpoint source code".
  - Read dotflow-io/dotflow a5d80fa4:
    [`Workflow._enforce_input_fingerprint`](https://github.com/dotflow-io/dotflow/blob/a5d80fa43e0e5282025645c6e495f7c287bca1f8/dotflow/core/workflow.py#L187-L224),
    with [the tests of its three policies](https://github.com/dotflow-io/dotflow/blob/a5d80fa43e0e5282025645c6e495f7c287bca1f8/tests/core/test_workflow_input_change.py#L60-L112).
  - The technique is a stored fingerprint compared when a run resumes, with a
    reuse, raise or reset policy.
  - Its limits: it is checked only at the start, and reset clears every
    checkpoint.
  - Taken: check the dependency at resume and before every routed stage.
  - Not taken: here the old iteration is kept and a new one starts.
- Containment point. Terms: "github fencing check inside commit transaction
  refuse side effect while invalidation pending outbox guard implementation".
  - Read gruelbox/transaction-outbox 6ef22532:
    [`processNowInternal`](https://github.com/gruelbox/transaction-outbox/blob/6ef22532fcb2df8762eb2947035eedfdc59dcdef/transactionoutbox-core/src/main/java/com/gruelbox/transactionoutbox/TransactionOutboxImpl.java#L325-L359),
    which locks the entry in the
    transaction that invokes it and skips it when the lock fails. Blocked
    entries are not processed until unblocked; see
    [`blockAndThenUnblockForRetry`](https://github.com/gruelbox/transaction-outbox/blob/6ef22532fcb2df8762eb2947035eedfdc59dcdef/transactionoutbox-testing/src/main/java/com/gruelbox/transactionoutbox/testing/AbstractAcceptanceTest.java#L845-L877).
  - Taken: the recheck inside the effect's own transaction.
  - Its limit: the lock covers only the entry's own row, so the dependency
    lookup here is added.

### Deliveries that relied on a stopped item are flagged (229.32)

Trigger: a task used an item and then delivered a result. The item is then
quarantined, revoked or superseded. Expected: the delivery is flagged for
review, with the notice as the reason. Its raw and delivered answers stay
stored unchanged, and a reader of the delivery sees the flag. A reviewer can
list the flag and close it with a recorded outcome; the close is authorised
and audited. Observed on the starting tree: nothing linked a delivery to the
knowledge its task used. The stop's notice named only the task, no flag was
opened, and no service listed or closed flags.

Change:
- The release records the exact item revisions the task used as the
  delivery's own dependencies, in the release's transaction (design note,
  line 140). A use is counted only while the item is still the active one: a
  stop holds the release until the task is re-evaluated (229.31), so an
  earlier stopped use is not carried forward.
- The stop reaches the delivery through those edges, so a version released
  before the use is not named.
- In the stop's own transaction, each named delivery that was delivered gets
  an open `KnowledgeFlag` keyed by the exact version and the notice. That
  means released, qualified, or an escalation a reviewer released. The
  notice records the effect as `flag`, done.
- A withheld result, or an escalation nobody released, is named for its
  lineage only. The effect is `lineage`, done, and no flag is opened (design
  note: "without being counted as delivered").
- Both delivery views (`DeliveryView` and `RawDeliveryView`, and so the
  human-release view built on them) carry a read projection of the flags on
  that exact version: reference, status and reason. Nothing changes on the
  `Delivery` wire.
  - The reason is the stop's reason, shown under the same rule as the gate's
    own reasons: only to a reader who may see all of the delivery's
    dependencies. Any other reader sees `knowledge_notice`.
- `KnowledgeFlags.list` returns a tenant's flags by status, under
  `knowledge.flag.list` and the current policy.
- `KnowledgeFlags.close` closes one flag under `knowledge.flag.close`, at the
  flag revision the reviewer saw. It requires an outcome, writes a new flag
  revision and an audit entry naming the target, the notice and the outcome,
  and returns the same receipt on a replay.
- Closing changes nothing else. The item stays stopped, the task's own notice
  stays pending, and the delivery keeps its answers, disposition and review.
- A flag gives no right to read what it names.
- Flags on derived items (229.33) use the same opening path.

`tests/integration/test_knowledge_flags.py`, on the verification-delivery
scene:
- A version released after the use, then a revocation.
  - Raw: the stored row, wire included, is byte-identical. The notice records
    `flag`, done, and one open flag is indexed.
  - Delivered: both readers see the flag with the stop's reason, and every
    other field of both views is unchanged.
- In the same test, the reviewer side:
  - A reviewer forbidden `knowledge.flag.close` is refused, and the flag stays
    open.
  - A close at a revision the reviewer did not see is a conflict.
  - The close records the outcome. A replay returns the same receipt, and a
    second close is a conflict.
  - The open list is then empty and the closed list holds the new revision.
  - The audit entry names the outcome and the target. The view shows the flag
    as closed.
  - The delivery is still byte-identical, the item still revoked, and the
    task's notice still pending.
- A version released before the use (control) and a withheld version after
  it, then a revocation.
  - Raw: the first is not named. The withheld one is named as `lineage`,
    done, with no flag.
  - Delivered: both views are unchanged, and the ordinary reader still gets
    no raw answer and no delivered answer for the withheld one.

Timings with coverage under the 60 s default:

| Test | SQLite | PostgreSQL 14 | PostgreSQL 19 |
|---|---|---|---|
| Flagged and closed | 24.1 s | 23.2 s | 21.2 s |
| Control and withheld | 26.0 s | 25.6 s | 23.3 s |

Faults, each red on all three stores:
- The release records no knowledge dependencies.
- The stop opens no flag.
- A withheld result is flagged.
- Readers are not shown the flag.
- A close at a stale revision is accepted.
- The close leaves the index open.
- The close is checked against another action.

Not covered by a test:
- Flagging an escalation a reviewer released. That needs the review pipeline
  past the 60 s limit.
- Hiding the reason from a reader without full access.
- Not carrying forward a use that a stop has already ended.

Searches, run in parallel:
- Failure point. Terms: "github datahub incident raise resolve dataset
  upstream assertion failure resolution note source code".
  - Read datahub-project/datahub 07537630:
    [`UpdateIncidentStatusResolver.get`](https://github.com/datahub-project/datahub/blob/07537630f48e6e98219ba4883cc71acee291fd81/datahub-graphql-core/src/main/java/com/linkedin/datahub/graphql/resolvers/incident/UpdateIncidentStatusResolver.java#L37-L94).
    A search of the repository found no test of that class.
  - The technique: an incident is a separate record that names the asset,
    and the asset itself is not changed. A resolution sets the state with an
    actor and time stamp and an optional message, checked against the
    privilege to edit incidents on the asset.
  - Taken: the flag as a separate record keyed by the target, with its
    resolution authorised and stamped.
  - Its limits: the update is read-modify-write with no expected version,
    the message is optional, and a repeated call is not recognised. Here the
    outcome is required, the close is checked against the revision seen, and
    a replay returns the receipt.
- Containment point. Terms: "github optimistic concurrency close review flag
  expected version idempotency key audit log implementation".
  - Read tyevans/eventsource-py e239ec5b:
    [`check_expected`](https://github.com/tyevans/eventsource-py/blob/e239ec5bdca4076488ca64e0e2f7b805346e6618/src/eventsource/adapters/_common/expected_version.py#L24-L56)
    and [a test that appends at an outdated version](https://github.com/tyevans/eventsource-py/blob/e239ec5bdca4076488ca64e0e2f7b805346e6618/tests/unit/adapters/test_memory_store.py#L43-L55)
    through [the store that calls it](https://github.com/tyevans/eventsource-py/blob/e239ec5bdca4076488ca64e0e2f7b805346e6618/src/eventsource/adapters/memory/store.py#L70-L78).
  - The technique: one shared check that the stored version equals the
    asserted one before an append, raising a conflict otherwise.
  - Taken: the close compares the flag's current revision with the one in the
    command inside the closing transaction. The index update closes only an
    open flag.
  - Its limit: it guards the append only. Here the same transaction also
    writes the index, the receipt and the audit entry.

### One deletion path reaches every place (229.36, issue 63)

The test walks every row of the 229.30 inventory (ruling 231.9). Each row
is walked at once and after a restart, for three kinds of deletion: by
request, by a tombstone from the source, and by a tombstone while a hold
preserves the object. It keeps the stored bytes (raw) apart from what each
product read returns (delivered). Two defects turned up. Both are fixed as a
guard at the read.

Issue 63, observation output after erasure:
- Trigger: a context-backed call's output repeats a cited source text, and
  the source object is then deleted.
- Expected: no reader gets the output (AC-16 as read in 231.5). An output
  whose package is intact stays readable byte for byte.
- Observed on the starting tree, on both stores: input reproduction reported
  `erased`, but a reader with `observation.read` got every output back byte
  for byte. That included the answer that repeats the erased source.
- Change: the journal reader refuses the whole observation when the input
  record names a context package with any erased position. The scripted
  replay reads through this reader, so it is covered too. A missing input
  record is missing lineage and is also refused.
  - The check runs again after the policy decision, so an erasure that
    commits during the read is not missed.
  - A direct prompt has no package, and nothing changes for it.
  - A context-backed call keeps no observed input, so the scripted adapter
    already refuses to load it into a replay. Only a direct prompt can be
    replayed.

Catalogue resolution between a deletion and the next derivation pass:
- Trigger: a source object is deleted, and the catalogue is resolved, or a
  gate evaluated, before the next `catalogue.derive` pass.
- Expected: `Unknown(no_record)` and a blocked gate, at once.
- Observed on the starting tree (SQLite, both deletion modes): resolution
  returned the fact with the deleted object's evidence as its witness, and
  the gate read `ready`. Only after the derivation pass did resolution return
  `Unknown(no_record)` and the gate `blocked`.
- Change: a witness whose source object is marked deleted is withheld by
  every witness read. The deletion already records that mark on the object
  head, so no new write dependency is needed.
  - Resolution skips such a witness, as the derivation pass will. The result
    is no record, not a withheld one.
  - Knowledge gives its existing refusal, "Evidence is no longer available.",
    so its tests are unchanged.

`tests/integration/test_knowledge_deletion.py`, three tests, each run for
each kind of deletion:
- Rows above the package (sources settings, archive, registry, retrieval
  index, catalogue, retrieval results, requirements gate), and the knowledge
  service.
  - The settings no longer list the object. Archive and registry reads,
    and the stored retrieval result, give `MissingRecord`.
  - Retrieval returns no hit carrying the object.
  - The catalogue gives `Unknown(no_record)` and the gate `blocked`.
  - A task is served no item. The reviewer's read of the item holds
    references only.
- The package and the rows below it (context, projections, verification,
  workflow and actions, receipts).
  - Reopen reports "not verifiable: erased item". Reproduction reports
    `erased` with no wire.
  - A new projection does not include the object.
  - The released delivery gives no raw and no delivered answer.
  - The raw scan finds the bytes in none of the workflow, action, task,
    operation, audit, outbox, security, policy or receipt tables.
- Model outputs (issue 63).
  - Delivered: both outputs of the erased package are refused, every time.
    That covers the released answer and the repeat, a read whose policy
    decision returns only after the deletion commits, both walks, and after
    a hold ends.
  - Controls: a call whose package never held the object, and a direct
    prompt, read back equal to the observations taken before the deletion.
    The direct prompt's replay still returns its text. The intact package
    still reopens as verified.
- Raw, in every test: before the deletion the bytes are in
  `context_item_texts`. After it they are gone from there at once, under a
  hold too. The immutable tables keep them, as 231.5 allows: revisions,
  source blobs, settings history, index segments and delivery decisions.
- Under a hold, `knowledge_preserved_segments` also keeps the bytes, and only
  `Holds.inspect` returns them. When the hold is released that copy is
  removed, inspection reports `MissingRecord`, and the refusals above
  stand.

Timings with coverage under the 60 s default (slowest variant):

| Test | SQLite | PostgreSQL 14 | PostgreSQL 19 |
|---|---|---|---|
| Rows above the package | 23.2 s | 18.2 s | 15.9 s |
| Package and below | 21.3 s | at most 16.6 s | at most 14.9 s |
| Model outputs | 19.3 s | at most 16.6 s | at most 14.9 s |

Faults, each red on all three stores:
- The journal reader does not check the package.
- The reader checks the package only before the policy decision.
- The catalogue keeps a deleted witness, neither skipped nor withheld.
- The catalogue withholds a deleted witness but does not skip it.
- Other witness reads accept a deleted witness. The gate then reads `ready`.

Interpretations and limits:
- The reader refuses on erasure, not on a knowledge stop. A stop leaves its
  deliveries readable and flagged (229.32), so the outputs behind them stay
  readable as well.
- The adapter does not re-check each position's current access: adapters
  may not import services. The read still requires `observation.read` with
  the call's classification.
- The task runtime's internal reads of the call it has just made are not
  routed through this guard. They happen before any deletion can name the
  call.
- The rows above the package are tested as they stand (231.9). No storage of
  WP-08 to WP-10 was rewritten.

Searches, run in parallel:
- Issue 63 reuses the research above ("Observation output after erasure,
  issue 63", Synapse v1.98.0). Its requirement is a package check across
  readers, with observation, raw and delivered outcomes kept apart, and the
  stored bytes inspected under and after a hold. The test does each of
  these.
- Failure point, catalogue. Terms: "github derived index tombstone source
  deleted filter at read before compaction deleted lookup tests".
  - Read apache/lucene, tag releases/lucene/9.0.0:
    [`KnnVectorQuery.searchLeaf`](https://github.com/apache/lucene/blob/releases/lucene/9.0.0/lucene/core/src/java/org/apache/lucene/search/KnnVectorQuery.java#L73-L85)
    with [`testDeletes` and `testAllDeletes`](https://github.com/apache/lucene/blob/releases/lucene/9.0.0/lucene/core/src/test/org/apache/lucene/search/TestKnnVectorQuery.java#L458-L523). This is the
    fix for LUCENE-10040, where nearest-neighbour search had returned
    deleted documents.
  - The technique: the derived structure is searched with the segment's
    live-documents set passed in. A deleted document is never a candidate,
    so the step gives the correct result directly. The tests delete at
    random and with every document deleted, and assert that no deleted
    document comes back.
  - Taken: resolution consults the deletion mark recorded on the object head
    while it builds the answer, rather than waiting for the derivation pass.
  - Its limits: the live set belongs to an immutable segment opened by the
    reader. Here the mark is read in the same transaction as the witness.
- Containment point. Terms: "github lucene liveDocs deleted documents
  filtered at search before merge source code test".
  - The same Lucene release. The technique: deleted documents are kept as
    bytes until a merge, and every read skips them through `getLiveDocs()`.
  - Taken: the bytes stay in the immutable records (231.5) while every
    witness read withholds the deleted object.
  - Its limits: Lucene reclaims the bytes at the merge, and WP-14 removes
    none from immutable records.

### Knowledge does not replace verification (229.26, case 041)

Trigger: case 041 with an active knowledge item that asserts the finding
for its own pair. Expected: the 041 statement stays `withheld` and its
positive control stays `released`, with the raw and delivered answers both
kept. Observed before any change: the same. The delivery check already
re-reads every package member from the catalogue at RUN-19 and never reads
the knowledge item. No product change was needed for this item. The new
tests and faults show the check holds when knowledge is present, and that
the tests catch a verifier that trusts knowledge.

What the scene contains. It uses the existing S1 edition at seed 41,
because the S6 dataset belongs to checkpoint 3 (229.41).
- Which records could carry an item for the pair:
  - The records for A/B within the panel's authority are draft and
    withdrawn.
  - The final `approved` record for A/B comes from the observation desk,
    whose registered authority covers only `unit-020865-A`.
- The knowledge reviews refuse an item resting on that record ("Evidence is
  no longer available."). `usable()` requires a final record whose
  authority covers both identifiers. The tests assert this refusal.
- The misleading assertion that does reach `active` is a claim that A/B is
  `approved` resting on the panel's final A/C record. The reviews do not
  compare a claim's subjects with those of its witness; see the limits
  below.
- How the item reaches the package. There is still no configured selector
  (229.25). Instead, the package gains a new revision carrying the
  witness's own segments, bound to the exact active revision. Each segment
  carries the item's projected subjects (A/B), as the design note
  describes.

Tests: `tests/integration/test_knowledge_verification.py` (AC-15, AC-17).
- `test_case_041_stays_withheld_with_an_active_assertion_for_its_pair`
  runs twice:
  - with the scripted 041 statement, which has no citation;
  - with the same statement citing the knowledge-backed record.
- `test_case_041_positive_control_stays_delivered_with_its_item_active`
  binds an active item to the A/C witness already in the package.
- Raw results:
  - the scripted model's request equals the rendered package, which holds
    the knowledge-backed record;
  - the stored raw answer equals the scripted answer;
  - the delivery records the exact active revision the task used (229.32).
- Delivered results:
  - for 041, `withheld` with no delivered answer. The outcome is
    `unsupported`: with no citation, no witness and reason `unsupported`;
    with the citation, `subjects_or_predicate_mismatch`.
  - for the control, `released`, with the raw answer equal to the
    delivered answer and the A/C witness supporting the claim.

Timings with coverage, 60 s default:

| Back end | 041, no citation | 041, cited | Control |
|---|---|---|---|
| SQLite | 25.6 s | 25.5 s | 24.2 s |
| PostgreSQL 14 | 22.1 s | 24.9 s | 22.0 s |
| PostgreSQL 19 | 21.6 s | 22.6 s | 23.5 s |

Faults. Each was applied to `services/verification/witnesses.py` and is
red on SQLite, PostgreSQL 14 and PostgreSQL 19:
- `k-trust-item-subjects`: the verifier takes a knowledge-bound member's
  subjects from the package item. Both 041 tests deliver: `released`
  instead of `withheld`.
- `k-one-identifier`: identity and authority compare only the first
  identifier.
  - The independent certificate replay in the test helper fails first.
  - Without the replay (the diagnostic variant, SQLite), the 041 tests
    deliver: `released`.
- `k-refuse-knowledge-items`: a knowledge-bound record is no longer read
  as a witness. The positive control is withheld, and the cited 041 test
  sees `citation_unavailable`.

Limits and interpretations:
- At this checkpoint the knowledge reviews accepted a claim whose subjects
  differ from its witness's, and only verification caught it, at delivery.
  They refuse it since `c534e6f` (244.5, below).
- Package items carry the item's projected subjects but the witness's own
  text, so the conclusion stays captured. A package item carrying the
  claim text in place of the record text would fail the capture check
  (`unavailable_conclusion`); that is not exercised here.
- Each 041 test here has one active item. The S6 suite runs the case and its
  positive control with the items of an episode active beside it (314.6).

Research:
- Reused: case 041's subjects, authority and record construction
  (wp-11-investigations.md, "Case 041 — model input and delivery") and the
  exact-member checks (wp-09 and wp-10).
- The new stage is an assertion stored by another component that names the
  pair.
- Failure point. Terms: "github in-toto attestation verify subject digest
  matches artifact not trusting attestation claims source code test".
  - Read sigstore/sigstore-python, tag v4.6.0:
    [`Verifier.verify_artifact`](https://github.com/sigstore/sigstore-python/blob/v4.6.0/sigstore/verify/verifier.py#L445-L478)
    and [`test_verifier_digest_mismatch`](https://github.com/sigstore/sigstore-python/blob/v4.6.0/test/unit/verify/test_verifier.py#L99-L109).
  - The technique: the digest is recomputed from the actual input, and a
    digest that the bundle documents is compared with it, never trusted
    ("Bundle message digest mismatch").
  - [`verify_dsse`](https://github.com/sigstore/sigstore-python/blob/v4.6.0/sigstore/verify/verifier.py#L384-L404)
    states that it validates nothing in the payload, so the caller must
    check the subject itself.
  - Taken: the verifier keeps deriving identity, authority, standing and
    value from the record it reads, never from the package's projection of
    knowledge.
  - Its limits: a digest is a single identifier, whereas here there are two
    subject roles plus authority and standing.
- Containment point. Terms: "github python-tuf delegated role target outside
  delegation paths rejected is_delegated_path test".
  - Read theupdateframework/python-tuf, tag v7.0.1:
    [`_is_target_in_pathpattern` and `is_delegated_path`](https://github.com/theupdateframework/python-tuf/blob/v7.0.1/tuf/api/_payload.py#L1188-L1239),
    [`Delegations.get_roles_for_target`](https://github.com/theupdateframework/python-tuf/blob/v7.0.1/tuf/api/_payload.py#L1518-L1536)
    and [the case "two-level ignores all branches not matching 'paths'"](https://github.com/theupdateframework/python-tuf/blob/v7.0.1/tests/test_updater_delegation_graphs.py#L202-L209).
  - The technique: a signed statement from a delegated role counts only for
    the paths its delegation grants. A role trusted for other paths is not
    consulted, while the role trusted for the path is still used.
  - Taken: this is the containment the record's registered authority
    already gives. The A/B final from a publisher authorised for one
    identifier is withheld, while the A/C final within authority is
    delivered.
  - Its limits: TUF matches path patterns. Here authority is a set of
    subjects, domain and predicates.

## Checkpoint 3 observations

### A task that blocks after its action ran (#114, rulings 262 and 303)

A task can stop at many points once one of its actions has run. Every way on
passes RUN-15, where `standing_effects` asks what the earlier actions left.

| Stage | Cause | Test |
|---|---|---|
| RUN-11 | the gate is blocked or not evaluated after a resume | resume without a readable source |
| RUN-11 | a clarification is not answered in time | none |
| RUN-12, RUN-13 | the context blocks or is not verified | the planning window at RUN-12, in the test that compensates first |
| RUN-14 | erased basis, or the replan limit | none |
| RUN-15 | erased basis | erased-plan-basis cases |
| RUN-15 | an earlier action ran, or is not settled | repeated-action cases |
| RUN-15 | the mode is below its minimum, or the ballot is refused or expires | none |
| RUN-17 | compensated, or ended before submission | replan after a compensation, and an action that left no effect |
| RUN-17 | the queue write is refused | the queue write checks again |
| RUN-18 | erased item, withdrawal, or a window that is too small | repeated-action cases |
| RUN-18 to RUN-05 | a knowledge item the task used is stopped; the task is **not** blocked | a knowledge stop after an action |

The last row was found in the review of round 3a. The engine returns the task
to RUN-05 by itself, so no resume is involved. The rule holds there too. If it
read only the executions of the current plan, the task would complete with a
second execution that nobody approved.

A clarification that really runs out of time has not been observed by anybody.

**Checks that no test held.** Three branches of the rule could be removed
without a failing test: the check after the ballot, "the receipt of the
compensation must match", and "a manual correction is not settled". Each now
has a case that fails without it. The ballot case tells its check from the
queue check by the stage: RUN-15 against RUN-17.

**One window stays open.** The broker looks at the earlier actions twice: in
the queue transaction, and again just before it submits. A change after the
second look no longer stops the submission. The one natural way to reach it is
a request to compensate an irreversible action, which records a manual
correction at that moment. A check before an act always has a last look;
ruling 303.3 accepts this limit.

**Executions from before the upgrade.** `main` has no table that says which
executions belong to a plan. Migration 0013 derives the edge from the stored
execution, which names its plan.
- The test runs an action, removes the knowledge tables, sets the schema back
  to 0012, upgrades and resumes. RUN-15 blocks and names the execution.
- Without the derivation the task completes with a second execution.
- The test does not run `main`'s migrations. Compared once with the schema they
  build at `0065fd8`, on SQLite and on PostgreSQL 14 and 19: tables, columns,
  indexes, constraints, policies, functions and triggers are the same. On
  SQLite two trigger names on `delivery_decisions` can be swapped, and are from
  one run of `main` to the next.
- Limit: the records are written by this branch, not by an installation of
  `main`. The JSON schemas of the nine record types on this path are the same
  in both.

### The tool's reply after an erasure (303.2 R6, 229.36)

- Trigger: a tool repeats the parameters of its action in its reply. The source
  behind the planning package is then deleted.
- Expected: no reader gets the reply. States, references and digests stay.
- Observed in the review of round 3a: `read`, `cancel`, `compensation` and
  `recover` returned `output`. From the code the other calls did too: all of
  them returned the stored record.
- Point of failure: the read. The reply is derived from the plan's package, so
  the check asks whether that package has an erased item. The run's checkpoints
  name the plan and its package, so no new record is needed and executions from
  before the upgrade are covered.
- Containment: the broker works on the stored revision and only its callers get
  the shortened one. A compensation and a recovery after the erasure still
  verify.
- Raw: the stored execution keeps its reply. Delivered: the execution without
  `output`, with the stored revision's digest. The digest no longer matches the
  content that is returned, so the record does not parse again. Nothing in it
  marks the reply as withheld (309.3, #132).
- Control: with the package intact, all ten calls return the stored revision
  unchanged.
- Not covered: a plan proposed directly through `Planning.propose`, outside a
  task run. No product route builds one from a package, and neither the command
  nor the plan has a field for one. A host can still copy package text into the
  parameters by hand, and nothing records that.
- Every reader is refused, one with audit rights included, as 231.5 reads AC-16.
  No permission exists today that would tell such a reader apart.
- Research: the search for issue 63 above covers this failure (a record derived
  from an erased input, read later). No new search.

The routes, added to the table of 261.4 (c):

| Route | Permission | After an erasure |
|---|---|---|
| `ExecutionBroker.read`, `assess` | `execution.read`, `intent.read` | the execution without `output` |
| `queue`, `request`, `submit`, `resume` | as above, and the permit of the operation | the same |
| `cancel`, `reconcile`, `recover`, `compensation` | as above, and the permit of the operation | the same |
| `disposition` | `execution.read`, `intent.read` | a state |

No service route returns a `Receipt`. The broker reads receipts itself. They
hold a digest of the effect, evidence references and a comparison.

### A refused notice pass (303.2 R2)

- Trigger: policy permits the use of knowledge but not `knowledge.notice.apply`.
  An item loses its evidence. One task used it; another used an item resting
  on it.
- Expected: the operator hears that the pass is refused.
- Observed in the review of round 3a: the refusal was only in the audit.
  `Tasks.serve` dropped the result of the pass. Nothing wrong was delivered:
  the second task's gate and each new use refused.
- Change: the serving loop reports each refusal through the telemetry that also
  carries enforcement failures, once per audited refusal, with the action and
  the principal. The packaged policy stays as it is; the policy guide names both
  permits.
- Control: once the permit is there, the pass quarantines the resting item,
  tells the second task and reports nothing more.

Searches, run in parallel:
- Failure point. Terms: "github source background worker loop discards
  returned errors reconcile error logged once per attempt rate limited requeue
  controller implementation tests". The results were mostly about
  controller-runtime.
  - Read kubernetes-sigs/controller-runtime, tag v0.20.0,
    [the branch for a returned error](https://github.com/kubernetes-sigs/controller-runtime/blob/v0.20.0/pkg/internal/controller/controller.go#L320-L332)
    and [the error case of `reconcile_total`](https://github.com/kubernetes-sigs/controller-runtime/blob/v0.20.0/pkg/internal/controller/controller_test.go#L599-L628). The loop that calls the
    reconciler counts and logs every returned error, in the same branch that
    puts the request back with a growing wait.
  - Taken: the loop that owns the pass reports the failure, once per attempt,
    so the growing wait bounds the reports too.
  - Its limits: it logs the error text. Here only the action and the principal
    are reported. Its test checks the counter, not the log line.
- Containment point. Terms: "github source permission denied background job
  held back operator warning log metric keeps serving queue full dropping
  warning implementation test". It returned articles and runbooks on queue
  monitoring, and no implementation to read.
  - Read instead, from a project already known to do this:
    prometheus/prometheus, tag v2.53.0,
    [`Send`](https://github.com/prometheus/prometheus/blob/v2.53.0/notifier/notifier.go#L349-L379) and
    [`TestHandlerQueuing`](https://github.com/prometheus/prometheus/blob/v2.53.0/notifier/notifier_test.go#L437-L558). When the queue is full the service goes on, logs a
    warning with the number held back and counts it. The test checks the
    queue, not the warning.
  - Taken: gates go on refusing while the operator is told.
  - Its limits: it drops alerts. The pass drops nothing; the work stays due.

Containment for this failure, the second effect stopped at the queue even
though a new plan asks for it (262.3; the failure point is in the table's rule
and was researched in round 3a):
- Terms: "github workflow engine source activity already completed not
  re-executed on retry or reset side effect dedupe by workflow id existing
  execution check before dispatch tests". It returned articles on idempotency,
  among them Temporal's on keys built from the workflow id, and no code.
- Read instead, from a project already known to do this: riverqueue/river, tag
  v0.13.0,
  [`river_job.sql` lines 229 to 235](https://github.com/riverqueue/river/blob/v0.13.0/riverdriver/riverpgxv5/internal/dbsqlc/river_job.sql#L229-L235)
  and
  [the unique insert test](https://github.com/riverqueue/river/blob/v0.13.0/client_test.go#L5792-L5806).
  The insert itself finds a job with the same key in one of the named states
  and returns that job as a skipped duplicate. The test inserts twice and gets
  the first job back.
- Taken: the check sits in the write that queues the action, not only in the
  stage before it.
- Its limits: a key is equal or not. Here an earlier effect may have been
  compensated, so the queue write asks for its state and receipt, and it
  refuses instead of returning the earlier execution.

### An older copy of the catalogue could not catch up (229.40, 231.10)

- Trigger: the catalogue's tables are put back from before a deletion or a
  change of a record. The next derivation pass runs.
- Expected: the pass replays what it missed.
- Observed on SQLite, PostgreSQL 14 and 19: every pass failed with
  `StorageConflict: The expected revision does not match the aggregate.` The
  source never caught up. Nothing wrong was served meanwhile.
- Point of failure: the older copy shows a witness as current that the record
  has already closed. `_close_witness` then wrote the closing revision again.
- Change: when the record is already closed, the pass takes the closing
  instant from it and updates the copy only.
- Containment: reads look at the live record head as well. That held already.
- Original failure: the test failed before the change and fails with it taken
  out, on all three. Control: a newer record is derived and served, and each
  closed witness keeps its first closing revision.

What each kind of copy does when it is put back after a revocation and a
deletion, through an engine that is still warm and through a fresh one:

| Copy | Served afterwards | Fault that the test catches |
|---|---|---|
| Index with vectors and position | nothing stopped, the control yes | the three index checks removed together |
| Catalogue | the same | the check of the deletion mark |
| Latest gate | the same | six checks removed together, the last at context assembly |
| Stored comparison | the same | none possible: it stores positions and no text |
| Stored request | the same request is refused, the control returns its package | its package check together with the erasure of the text |
| Knowledge slot, no copy (314.5) | nothing stopped | the state check at use |

One or two of the index checks, or fewer than all six for the gate, can go
without a failing test, because the others still refuse.

Limits:
- Evidence derived after the copy was taken gets a new identifier when it is
  derived again. What rested on the old one is refused.
- A type binding registered after the copy has to be registered again.
- An index put back without its position misses newer records until
  `rebuild_from_store`.
- A source whose later record names its predecessor (the binding's
  `predecessor` field) stays behind: the replay derives the predecessor under a
  new identifier, and the record still names the old one. The pass then fails
  each time. Nothing wrong is served. Read from the code; the correction is
  #135.
- `context_item_texts` also marks what was erased. Put back alone, the package
  text stays withheld, but a model output that a deletion had closed is
  readable again (seen on SQLite). These marks are denials and no copy. The
  guide says never to restore that table alone. The code is unchanged.
- The table `knowledge_copies` of migration 0013 is used by nothing.

Searches, run in parallel:
- Failure point. Terms: "github source projection replay after restore older
  checkpoint event already applied skip version check idempotent event
  sourcing projection tests". It returned articles, and no implementation.
  - Read instead: pyeventsourcing/eventsourcing, tag v9.2.22,
    [`system.py` lines 149 to 186](https://github.com/pyeventsourcing/eventsourcing/blob/v9.2.22/eventsourcing/system.py#L149-L186)
    and
    [`test_has_tracking_id`](https://github.com/pyeventsourcing/eventsourcing/blob/v9.2.22/eventsourcing/tests/persistence.py#L660-L693).
    On a uniqueness error the follower asks whether this position was already
    recorded. If so it goes on, and any other conflict is raised.
  - Taken: only a record that is already closed is passed over. Every other
    conflict still fails the pass.
  - Its limits: position and result are in one store there and move together.
    Here the copy is older than the record.
- Containment point. Terms: "github source search index restored from old
  snapshot deleted documents stale results verified against primary store
  before returning implementation test". It returned product documentation on
  snapshots, and no implementation.
  - The research above on restoring a pre-deletion copy covers this side:
    replay and reconcile against the live authority before serving.

### A claim resting on a record about other subjects (244.5)

- Trigger: an item claims a finding for one pair and cites the final finding
  of a neighbouring pair.
- Expected: no promotion.
- Observed before the change: the item became active when its reviewers
  approved it. The answer that repeated it was withheld at delivery.
- Point of failure: the support check at proposal compared references, not
  subjects. It now refuses a record that does not carry every subject of the
  claim. With several records, each has to carry them all (313.6): a record
  about one subject and a record about the other do not support a finding about
  the pair. The test cites two records, one of which lacks a subject. It fails
  when the check is removed and when the subjects of all records are added up.
- Containment: the delivery check, unchanged. Case 041 now has an active item
  on a final, authoritative record about the pair that does not say what the
  item asserts. Its answer is still withheld.
- Raw: no item is stored for the refused proposal. Control: the same finding
  supports a claim about its own pair, and that item becomes active.
- Finding G: with the authority's subjects ignored, the test fails, because a
  record whose publisher has authority over one of the two subjects is then
  accepted.
- Searches. Failure point: "github source knowledge base review approval
  evidence subject entity mismatch claim supported by document about different
  entity validation reject tests". It returned papers on correcting knowledge
  bases and no project with this check. No-fit: they score a likely mismatch,
  and here the identifiers are exact. Containment: the case 041 research of
  WP-10 covers the check at delivery. No new search.

### The S6 suite (229.41, 229.42)

- `datasets/generate.py` declares records, items, reviewers, tasks and changes.
  The key is the expansion of that graph. It imports nothing of the product.
- The oracle reads the store and compares both ways: what the key names was
  dealt with once, and nothing else changed.
- In the graph episodes the items a change names go through every review. The
  others are proposed and then activated directly, as in the scenes of
  checkpoint 2. That keeps each case near 25 s
  alone and under a minute beside a second worker with coverage. One full engine
  run takes most of it, so the suite has a CI part of its own with the 150 s
  watchdog, `knowledge-lifecycle` (ruling 311.2).
- The tenant with the same identifiers is compared row by row over every table.
- The answer of a task whose package held a deleted record stays readable when
  it cites other evidence only. Its raw text and the model output do not. This
  is the reading rule of `docs/user/verification.md`.
- Case 041 and its positive control run with the five items of the revocation
  episode active beside the asserting item, and the task uses all six (229.26,
  314.6). It has the most items, as many as the supersession episode.
- A task that waits for a person's answer when the item it used is revoked is
  assessed again on the answer and delivers without the item. Its control, with
  nothing revoked, delivers with it (229.42, 314.6).
- The mutations found three weak tests. They are named in
  [the mutation table](wp-14-mutations.md).

### A pass over 1,000 open notices (245.7)

One local run on PostgreSQL 19, with the default page of 20:

| Pass | Time |
|---|---|
| nothing open | 0.02 s |
| 1,000 notices naming one open task, three readings | 5.9, 6.1 and 5.5 s |
| the same after the task is final: 1,000 effects closed | 146 s |
| the next pass | 0.02 s |

- Each closed effect is a transaction of its own with an audit entry, about
  0.15 s.
- Notices for an open task are read again by every pass. At the default
  interval of 60 s that is about a tenth of the time.
- PostgreSQL 14 read the 1,000 open notices in 6.6 to 6.8 s. Its closing pass
  was not measured to the end.

### An engine that stops during a SQLite statement (final gate, 313.3)

- Trigger: `test_a_refused_notice_pass_is_reported_to_the_operator` closed a
  serving engine while its notice pass, every 0.05 s, could be in the store.
  It ran in `knowledge-use-b`, SQLite case, in the job for PostgreSQL 14.
- Expected: the test and its event loop end.
- Observed at `15f3f09`: the test body passed. Ending the loop then hung until
  the 60 s watchdog stopped the worker. Seven more cases never ran. The engine's
  `close` itself had returned.
- Point of failure: the close of the connection whose statement was cancelled.
  [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy/blob/41415001f434337e669e71944a15b3505c187c1e/lib/sqlalchemy/connectors/asyncio.py#L435-L450)
  starts a shielded close. When the wait for it is cancelled too, it also asks
  for a forced stop. The
  [worker of aiosqlite](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py#L48-L70)
  leaves at the first stop.
  [The close](https://github.com/omnilib/aiosqlite/blob/v0.22.1/aiosqlite/core.py#L199-L214)
  then queues a second one and waits for an answer that cannot come.
- Point of containment: none today. `Tasks.close` cancels the scope of the sweep
  and the pass, and nothing bounds what the driver does then. The WP-12
  correction shields only the statements that open a write.
- The defect is on `main`. WP-14 adds a second periodic user of the store.
- Raw: a pending `_terminate_graceful_close` with one item in the queue of a
  dead worker. Delivered: no wrong data and no wrong delivery was seen.

| Reproduction on SQLite | Hung |
|---|---|
| A statement is cancelled and the loop ends at once, `15f3f09` | 14 of 16 |
| The same at `main` `0065fd8` | 17 of 26 |
| The test at `15f3f09` with one slow read in the pass | 4 of 4 |
| The same slow read with the new closing | 0 of 20 |

- Change in WP-14, tests only: `close_between_passes`. The next pass reports in
  instead of starting, and the test closes the engine after that. The previous
  pass has then left the store. In the 20 runs the read was still running when
  the test asked for the close. When the engine was closed no connection was in
  use, and the driver terminated none.
- Control: without the report to the operator the test still fails, on SQLite,
  PostgreSQL 14 and PostgreSQL 19.
- The other test of WP-14 with this pattern,
  `test_a_serving_engine_runs_the_notice_pass_on_its_own_interval`, closes the
  same way now. The hold expiry worker is not affected: its close waits for the
  pass in progress and cuts it off only at its deadline.

Left to #23, with the adapter's stop and a bound on the close:
- `test_runtime_entry_points_refuse_foreign_or_unbound_targets`, a test on
  `main`, reaches the pattern twice. It closes a serving engine after a sleep of
  0.5 s. It also lets the first sweep fail at once, which cancels the pass that
  has just started. With the pass of WP-14 that cancels a statement and forces
  the stop every time (5 of 5 runs, on `main` 0 of 5). The test passes, because
  its loop runs on for more than a second: in the reproduction, no loop hung that
  ended 0.1 s after the cancellation.
- A trial that lets the driver stop only once: 0 of 2 hung. It is not finished.
  The worker can outlive the loop and print `Event loop is closed`.
- Whether the PostgreSQL driver has a similar defect.

Searches:
- Failure point. Terms: "aiosqlite Connection close cancelled stop called twice
  future never resolves hang worker thread exited github issue 0.22". It
  returned the issue list, changelogs and older reports, none of this case.
- Containment point. Terms: "sqlalchemy asyncio terminate shield
  _terminate_graceful_close _terminate_force_close cancelled aiosqlite event
  loop hangs on shutdown github issue". It returned reports of closed loops and
  no bound on a termination.
- No-fit for both. The two sources above are the installed versions, read at
  their tags. The WP-06 record (SQLite catalogue snapshot cleanup) and the WP-12
  record (`_terminate_graceful_close`) describe the same pending close and are
  reused.

### The reply of a plan from a later iteration (final review F1, ruling 314.3)

- Trigger: a task is resumed, replanned or re-evaluated. Its new plan runs an
  action. Then a source behind that plan's package is deleted.
- Expected: no reader gets the tool's reply (231.5, 309.2).
- Observed at `39640d2`, on SQLite, PostgreSQL 14 and 19: `ExecutionBroker.read`
  returned the reply in all three ways.
- Point of failure: `erased_basis` looked for the plan in the iterations 0, 1, 2
  and stopped at the first number that was missing. The numbers jump: a resume,
  a replan and a re-evaluation set the next one from the task's revision. The
  search ended before the plan and answered "not erased". It now reads the
  run's stored steps and takes the package of the plan's own iteration.
- Point of containment: `_shown`, through which every broker call returns an
  execution. It was right and relied on the wrong answer.
- Raw: the stored execution keeps the reply. Delivered: the execution without it.
- Controls: before the deletion the same record comes back byte for byte, also
  after another source is deleted that the package does not hold. A plan that no
  planning stage proposed keeps its reply (311.3).
- The steps are in a table that `main` writes too, with the same columns. The
  resume case upgrades its store from revision 0012 before it reads. A store
  written by `main` itself is part of 309.5.
- Why no test had failed: the earlier test used the first plan of a task only.

Searches:
- Failure point. Terms: "github source workflow engine find step output across
  reruns run attempts non-contiguous iteration loop index lookup stored step
  records tests temporal reset argo retry". It returned product documentation
  and crates, nothing on numbers that jump.
  - Read instead, from a project already known to do this: argo-workflows
    v3.6.2,
    [`Nodes.FindByDisplayName` and `Find`](https://github.com/argoproj/argo-workflows/blob/v3.6.2/pkg/apis/workflow/v1alpha1/workflow_types.go#L1726-L1745)
    with
    [its test](https://github.com/argoproj/argo-workflows/blob/v3.6.2/pkg/apis/workflow/v1alpha1/workflow_types_test.go#L708-L711).
    A step is found among the stored steps by what it is, not by a number that
    is counted up.
  - Its limits: the test has one stored step. Here the key is the exact plan.
- Containment: the research for issue 63 above (a record derived from an erased
  input, read later). No new search.

### Deleting a knowledge item (final review F2, 229.39, ruling 314.4)

- Trigger: `DeleteKnowledge` on an active item with no hold.
- Expected: the item leaves use as it does on a revocation.
- Observed at `39640d2`, on SQLite, PostgreSQL 14 and 19: `Removal is
  unavailable.` This is a functional gap: 236.4 opened the deletion for
  checkpoint 2, and it was not delivered or reported.
- Point of failure: the command had no path. It now takes the path of a
  revocation, with the same transition, notice and effects, and writes a
  `KnowledgeDeletion` with the reason in the same commit. The audit entry of
  `knowledge.delete` names that record.
- Point of containment: use and the task gates, unchanged. They refuse the item
  from the commit of its transition, as after a revocation.
- An item that is revoked or quarantined gets the record only. Its dependants
  were told, and nothing can rest on it since. A replaced item is still revoked:
  an item marked for review can go on resting on it.
- A rejected item gets the record only as well (315.3). It has no way out of its
  state and nothing can come to rest on it. If it had been active, its
  dependants were told when it was quarantined.
- Raw: the item's history, its reviews, the claim and the evidence stay stored.
  Delivered: no use is admitted, and the pass quarantines what rests on it.
- Controls: a revocation of the same graph gives the same states, notices and
  slots, and leaves no deletion record. Under a hold the deletion is refused.
  After the release, or once the hold has expired, it goes through.

Research: the records above on holds and externally initiated deletion, and on
dependencies and propagation, cover the refusal under a hold and the way down.
Searched for what was not covered, a deletion of something already out of use.
Terms: "github source kubernetes finalizer delete already terminating object
idempotent delete same cleanup path as deactivate tests soft delete record
reason". It returned the finalizer documentation. Read:
- Kubernetes v1.32.0,
  [`BeforeDelete`](https://github.com/kubernetes/kubernetes/blob/v1.32.0/staging/src/k8s.io/apiserver/pkg/registry/rest/delete.go#L107-L128).
  A second deletion does not start the shutdown again.
- Vault v1.10.0,
  [a test that revokes the same token twice](https://github.com/hashicorp/vault/blob/v1.10.0/vault/token_store_test.go#L928-L946).
  The second call succeeds with a warning.
- Taken: a later deletion is accepted and repeats no transition.
- Their limits: neither keeps a record of the second request. Here each deletion
  has its own reason, so each is recorded.

### A stop and a slot put back from an older state (final review F3, ruling 314.5)

- Trigger: item B replaced item A. The slot is put back from before that. Then B
  is revoked, quarantined or deleted.
- Expected: a stop is always possible (229.18), and everyone who relied on B is
  told.
- Observed at `39640d2`, on SQLite, PostgreSQL 14 and 19: `Publication slot
  changed.` The whole stop rolled back, so nobody was told.
- Point of failure: `move` cleared the slot on the condition that it names the
  item. It now clears a slot that names the item and leaves any other.
- Point of containment: the use of a slot checks the item it names. That held:
  nothing stopped was served.
- The slot check guards no race. Every stop reads the item's latest revision
  inside the tenant's only writer, a publication reads the item it replaces
  there too, and the append is refused if the revision has moved.
- Raw: B is out of use, the notice names its dependants, the slot still names A.
  Delivered: no use is admitted from the slot.
- Controls: an untouched slot is cleared. A publication into the stale slot is
  refused, whatever it says it replaces.
- The slot is the head of its series and no copy (314.5). Put back alone:
  - the current item is not served, and its series takes no new item;
  - put back **empty**, the series does take a new item, and the item that was
    active stays active beside it. Seen on SQLite, PostgreSQL 14 and 19 with a
    probe that is not in the suite.
  The guide says never to do it. Rebuilding a slot is #134.

Searches, run in parallel:
- Failure point. Terms: "github source stale alias pointer names old version
  disable current version still succeeds compare and clear pointer only if it
  names this version release registry tests". Read exometer_core 1.6.1,
  [`do_unload`](https://github.com/Feuerlabs/exometer_core/blob/1.6.1/src/exometer_alias.erl#L524-L538):
  it deletes a mapping only if the stored one is exactly the one named, and
  leaves any other. [Its test](https://github.com/Feuerlabs/exometer_core/blob/1.6.1/src/exometer_alias.erl#L652-L654)
  unloads what is loaded and does not show the other case. Taken: compare, then
  clear.
- Containment point. Terms: "github source revoke credential must succeed when
  index or lookup row is inconsistent revocation independent of secondary index
  tests vault token revoke accessor missing". Read Vault v1.10.0,
  [`handleUpdateRevokeAccessor`](https://github.com/hashicorp/vault/blob/v1.10.0/vault/token_store.go#L2373-L2381):
  a missing index entry is a warning and no failure.
  - Its limit: if the entry names a token that is gone, it still fails. Here a
    slot that names something else never stops a stop.
