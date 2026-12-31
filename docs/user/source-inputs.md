# Reading source documents

An installed parser accepts a request context and a record from a snapshot in that tenant. The result is a tuple of segments with a citation inside the record. Each segment carries the literal trust value `untrusted`. Parsing a document establishes neither its authority nor its classification.

```python
from eaief.kernel.plugins import discover_plugins
from eaief.model import SourceRecord


async def read_document(ctx, snapshot_ref, data):
    record = SourceRecord.from_bytes(
        locator="manual.md",
        snapshot=snapshot_ref,
        media_type="text/markdown",
        raw=data,
        acl=(),
    )
    parser = discover_plugins("eaief.parsers")["markdown"].factory({"raw_bytes": 65536})
    return await parser.parse(ctx, record)
```

Use `from_bytes` for retrieved files, query results and response bodies. It preserves all octets as canonical RFC 4648 base64. `record.raw_bytes(maximum)` recovers them within the given limit. Existing records with a plain `content` string still use UTF-8. These optional wire fields are in version 3 of the domain contract. [Domain contracts](domain-contracts.md)

| Registration | Accepted media | Segment location |
|---|---|---|
| `text`, `markdown` | `text/plain`, `text/markdown`, respectively | `line:N` in decoded text, one-based, excluding the terminator |
| `html` | `text/html` | `chars:start:end` in decoded source, zero-based and end-exclusive. For a character reference, apply HTML unescaping to the cited slice. Script and style contents are omitted. |
| `csv` | `text/csv` | `cell:row:column` in the declared dialect, both one-based. Cells preserve formula-leading text and quoted newlines. |
| `json` | `application/json` | `json:` followed by an RFC 6901 pointer. String escapes resolve to the string value. Number text retains the original token. |
| `jsonl` | `application/x-ndjson`, `application/jsonl`, `application/jsonlines` | `line:N/json:` followed by a pointer within that physical line |
| `pdf` | `application/pdf` | `page:N`, one-based, containing the page's extracted text |
| `docx`, `pptx` | Standard Office Open XML document and presentation media types | Internal part name followed by `#text:N`. The ordinal identifies a body text run or a slide text run. |
| `xlsx` | Standard Office Open XML spreadsheet media type | Worksheet part name followed by `#cell:A1` or the corresponding cell address. Formulas are returned as literal text. |

Install `eaief[docs]` for PDF and Office Open XML. Those formats use local streams and internal package relationships. The PDF text profile supports unencrypted documents with unfiltered or Flate-compressed streams. Scans require a text layer. Word coverage is the document body, and presentation and workbook coverage follows the main document's slide and sheet references. External resources are never fetched. A malformed or excessive input raises `InvalidValue` before any segments are returned. The caller receives `ConfigurationError` when an optional reader is unavailable.

All factories accept positive integer `raw_bytes` (1 MiB), `expanded_bytes` (4 MiB), `depth` (64) and `segments` (10,000). The limits apply per record. Office parsing charges the expanded sizes of all package members, including unused members. PDF parsing limits stream decoding, document structures, the page tree and extracted text. CSV also accepts a `delimiter` of comma (the default), semicolon, tab or vertical bar. The Python CSV reader's field-size limit also applies. Text defaults to strict UTF-8. A MIME `charset` may declare ASCII, UTF-8 with BOM handling, UTF-16, UTF-32, ISO-8859-1 or Windows-1252. Undecodable bytes, unsupported codecs and ambiguous JSON keys cause a refusal.

## Outbound HTTP

`eaief.adapters.http.HTTPClient(allow_hosts, limits)` performs a bounded GET. An exact name matches just that name. An entry beginning with a dot matches subdomains beneath it. Hosts and allow-list entries use the same IDNA normalization. Empty policy permits no destination. Use `allow_http=True` only for a source requiring cleartext. Each accepted hop resolves once, vets every address, then dials a numeric address. HTTPS verifies the origin name. A redirect to another origin drops all caller-supplied headers. A TLS downgrade fails. Environment proxy settings have no effect.

`Limits` defaults to 2 seconds each for connect and read, 5 seconds total across all hops, 3 redirects, 16 KiB of response headers, 64 KiB of received body and 1 MiB of expanded body. The client accepts identity encoding or one complete gzip member. It rejects ambiguous control headers, informational responses and trailers. A successful `Response` exposes the final URL, status, headers, original payload in `raw` and decoded bytes in `body`. Conditional requests can supply `If-None-Match` or `If-Modified-Since`. A 304 has an empty body and retains representation headers.

Webhook and OPA delivery retain fixed-endpoint POST semantics on this transport. A redirect is returned to the publisher as a non-success status. OPA retains the existing explicit trusted-server integration. [Event sink configuration](event-sinks.md)

## Synthetic scenarios

Run the following from a checkout. Supply a fresh output directory.

```sh
python datasets/generate.py --seed 41 --output generated-scenarios
python datasets/generate.py --check
```

Each scenario has a manifest of file hashes, generator version, seed and scope, plus a separate answer key. S1's `corpus/` contains source documents. The answer key identifies the required pair, authority, predicate and final status for case 041 and its supported control. S2 contains three executable SQLite SQL dumps. Load each dump into a separate database using `sqlite3.Connection.executescript`. SQL dumps are the portable dataset bytes. SQLite creates its native storage files at use time. S6 holds knowledge items, reviewers, tasks, holds and changes, with a key that names what each change reaches. Keep answer keys outside the documents being ingested. [Generator](../../datasets/generate.py)

## Registering a source

Construct `eaief.services.sources.Sources` with the installed policy enforcement service and a mapping of secret providers. Call `register(context, source_ref, connector, configuration, secrets, authority, ceiling)` with a first-revision source reference and public options in a `JsonObject`. Supply credential references in a separate mapping. For example, a SQL source expects the name `database`. Its referenced value is the SQLAlchemy address. The registry stores only the reference.

Registration returns a revision reference. Pass it to `transition(context, ref, SourceState.VALIDATED)`, then pass the returned revision to the active transition. Validation and activation check the plugin declaration and probe the source. Use `configure` to replace public settings or secret references and `assign` to change authority and classification. Each mutation takes the prior revision, returns the new one and uses the request identifier for idempotency. The access decision and committed change appear in the tenant's chained audit. The existing state machine governs suspension, degradation, recovery and terminal revocation. [Registry implementation](../../src/eaief/services/sources/registry.py)

Grant `admin.source.register`, `admin.source.configure`, `admin.source.authority` and the required `admin.source.<destination-state>` actions explicitly or through an administrative selector. Grant `source.read` separately. Its methods read an exact registration, capture an active or degraded source, and fetch a record by source revision, snapshot reference and locator. A stale source revision cannot start a new capture. A permitted reader can re-fetch a retained snapshot after suspension or revocation. Each re-fetch requires its own `source.read` decision and uses the original source scope. A revision that a deletion has since followed is no longer returned through any snapshot or historical registration, also when identical bytes return later at the same locator. The same rule applies to retrieval with history, catalogue witnesses, stored segments and citations. A quarantined locator is withheld from every read until it is released or a later capture is accepted. The quarantined capture itself stays withheld, through its snapshot, later snapshots that hold it unchanged and its registration, until that capture is released, also after a later capture is accepted. A quarantine is not a deletion: after the release, an earlier snapshot returns its own revision again. A page of records leaves such a record out and can be shorter than its limit. The stored bytes stay in the archive. One limit remains: a snapshot taken through `Sources.snapshot` and never ingested has no quarantine record of its own, so it can return bytes that a later capture had quarantined. Ingest each snapshot you take. [Issue 107](https://github.com/FBAMBOO/eaief-product/issues/107) [Policy selectors](policy.md)

| Connector | Public configuration and behavior |
|---|---|
| `memory` | `records` maps relative locators to UTF-8 strings. The registry stores this operator-supplied fixture as individual inputs and reconstructs it on a settings read. Captures preserve deterministic content and sorted pagination. |
| `filesystem` | Set `root` to an operator-controlled directory. The connector skips symbolic links and special files, checks sizes before reading, and compares immutable captures for deletions. An opened regular file with more than one hard link receives the refusal `multiple_links`. Set the boolean `allow_hardlinks` to `true` to accept stable files with multiple names. It defaults to `false`. |
| `git` | Set `root` to a local repository and `commit` to a full commit ID. To observe a later commit, change the pin. Snapshot versions are commit IDs. A private bare repository reads blob objects without checking out files, running hooks, fetching objects or applying worktree configuration. Tree links, submodules and external object stores supply no records. |
| `sql` | Configure `relation`, `columns`, `key`, integer `watermark` and boolean or 0/1 `deleted`. An optional `namespace` identifies a schema. The selected relation must expose one row per key. Advance the watermark on every update, including a deletion, and retain deletion-marker rows until they have been captured. The connector includes ties at the current watermark and preserves unaffected rows. The row limit includes ties and a window that overflows is refused. Rows normally become canonical JSON documents. To retrieve stored document bytes, add both `content_column` and `media_type_column` to the options and list them in `columns`. Binary content is preserved and SQL text uses UTF-8. SQLite and PostgreSQL have verified read-only connections and statement deadlines. Other installed SQLAlchemy dialects require a database read-only transaction and a supported timeout. |
| `http` | Set a credential-free `url` and `allow_hosts`. A `locator` selects a single document. Otherwise serve JSON pages with a `records` array of `locator`, `media_type` and `content`. For binary content set `content_encoding` to `base64`. An optional positive integer `next` requests the next page on the same endpoint as `?page=N`. The client caches each page's ETag and Last-Modified validators and restores the original bytes on a 304. Select a GET operation from a local JSON OpenAPI file with `openapi_file` and `operation_id`. References must be local fragments. The optional `authorization` credential is resolved at use. |

The file-system check uses the link count reported by the operating system. Some file systems always report one. A count above one does not identify whether the second name is inside or outside the registered root. A change to the reported count during a read discards the observation, including when hard links are enabled. Linux behavior was verified locally. Windows behavior is unverified. Control who may write to the root even with the default setting.

## Capture limits and refusals

| Option | Default | Effect |
|---|---:|---|
| `max_records` | 1,000 | Maximum record observations in a capture, including refusals. A SQL change window also counts deletion-marker rows. |
| `max_record_bytes` | 1,048,576 | Refuse an oversized record and continue. |
| `max_snapshot_bytes` | 16,777,216 | Bound the retained record bytes in an inventory. HTTP also bounds the cumulative size of received or expanded pages, whichever is larger per page. |
| `max_pages` | 50 | Maximum HTTP pages in a capture. |
| `timeout_ms` | 5,000 | SQL statement deadline in milliseconds. |

`Sources.discover` returns the records of a pinned snapshot in locator order. The accepted JSON, CSV or HTML document can use names such as `authority` and `classification_ceiling` in its content. The source keeps its administrator-assigned authority. A refused entry identifies its locator, reason, measured size and digest when available. An oversized file detected before reading has its observed size and a null digest. A digest on an oversized SQL or HTTP record identifies the received bytes. Those bytes are discarded. Undecodable or unreadable entries can sit between valid records on the same page.

A missing root, an unavailable connection, a refused destination or a snapshot-level budget failure leaves the last published snapshot available. Budget failures identify the limit. Snapshots retain one manifest entry per locator and one validator record per HTTP page. Repeated document bytes share one blob per tenant across snapshots and sources. A pinned fetch verifies both byte count and SHA-256. Lexical connector search uses the locator. Operators can supply an existing `FileBlobStore` to `Sources(..., blobs=...)`. The default SQL store keeps raw blobs in a tenant-scoped table.

Suspension and revocation keep the archived observations for provenance. Erasure, orphan collection and retention periods remain open. Ingestion records capture refusals as quarantine items. [Source storage](persistence.md)

## Ingesting a registered source

Construct `Ingestion(sources)` from the governed `Sources` service. Call `await ingestion.run(context, active_source_ref)` under a `source.ingest` permit. The result gives the run ID, the resulting source revision, the pinned snapshot and the access decision. Use `await sources.current(context, known_source_ref)` to resolve the current lifecycle revision after a failed run. A run accepts active and degraded sources.

The default batch size is 64 records. One tenant-scoped lease covers every revision of the same source. A second caller receives a storage conflict immediately after the store's bounded writer acquisition. The default lease lasts 300 seconds and is not renewed during the run. Configure `batch_size`, `lease_seconds` and `transport_attempts` on `Ingestion`. An expired holder cannot publish a manifest or commit a batch after a successor takes over. A fresh run resumes the saved snapshot and stream position, then checks for a newer capture.

The worker makes up to three attempts per transport operation by default. A destination refusal records the policy rule and ends the run on the first attempt. Exhausted transport attempts mark the run failed and request a transition to degraded. Successful completion on a degraded source requests recovery to active. Supply a tenant-matched `lifecycle_context` with explicit `admin.source.degraded` and `admin.source.active` permissions when ordinary operators run ingestion. Without a separate lifecycle principal, these actions require the permissions of the caller. All state transitions have their own policy decisions.

One information object identifies a tenant, source and locator. An add, changed digest or reappearance writes an immutable raw revision and an outbox notice. Deletion writes a withdrawal revision and the connector's tombstone. The withdrawal keeps the last retrievable content's provenance. An unchanged digest produces no object revision, domain notice or per-record audit. The run decision and lease bookkeeping remain visible. `await ingestion.read(context, source_ref, locator)` authorizes the read on the source with `source.read` and returns the current available object. This method does not apply the object’s own access list. Later retrieval and delivery must enforce that list. A withdrawn or withheld locator raises `MissingRecord`. The object's provenance identifies the exact source revision, snapshot, locator, blob SHA-256, retrieval time and permitting decision. To read the original bytes, call `sources.fetch` with those first three fields. Once a deletion follows that revision, the fetch raises `MissingRecord`; a later admission is read through its own snapshot. A local deletion of a file that is still at its source holds while the file is unchanged: later captures do not admit it again. A change at the source, or a disappearance and return, admits a new revision, and no earlier revision comes back into use. To keep a file out, remove or exclude it at the source.

## Quarantine and administrative release

Within a source configuration, `ingestion` accepts positive integer `raw_bytes`, `expanded_bytes`, `depth` and `segments`. Defaults are 1,048,576 bytes, 4,194,304 bytes, 64 levels and 10,000 segments. An optional `json_schema` validates JSON documents against a local Draft 2020-12 definition. For example, `{"ingestion":{"json_schema":{"type":"object","required":["notice"]}}}` requires a notice field. The independent connector capture budgets still apply.

Refused entries and documents that fail decoding, parsing, schema, media type, classification or resource limits are recorded separately. An unexpected parser exception has reason `parser_exception`. Its `exception_type` is the class name. The message is discarded. Other records in the same batch continue. An operational error or exhausted runtime resource fails the run, degrades source health and leaves the batch at its saved position for retry. `await ingestion.quarantine(context, source_ref, snapshot_ref, locator)` requires `admin.quarantine.read` and returns the item, its reason, size and digest when known. A file refused before its bytes were retrieved has no digest. `eaief.source_document` revision 1 carries each accepted document's media type and located text segments. Each segment has `trust="untrusted"`.

After correcting the registration or parser configuration, call `await ingestion.release(context, current_source_ref, snapshot_ref, locator)` with `admin.quarantine.release`. Success makes an eligible observation available and marks the item released. A false result leaves the item quarantined. The check uses the archived bytes, the current ceiling and the latest manifest entry. Bytes that were never captured require a new capture. Snapshot erasure and retention policies remain a limitation of this work package.


When a previously available locator fails an intake check, the same batch saves the quarantine item, marks the last accepted content revoked in a new revision of the same object, publishes a revision notice naming quarantine and its reason, and advances the cursor. The stored head identifies the quarantine snapshot. Consumers replaying the notices remove the object when they see the revoked revision. Source deletion has its own notice and tombstone, including a deletion that takes place during quarantine. A locator first seen in quarantine has no object history.

An administrative release, corrected capture, or return to the previously accepted bytes publishes a new raw revision under the original object ID. Repeating an unchanged quarantine leaves the object history, notices and per-record audit unchanged. The untouched locators remain available throughout. A quarantine of a previously accepted locator is a withdrawal of its object: context packages that cite it are invalidated, a knowledge stop is recorded, tasks and deliveries that relied on knowledge resting on it are told, and the next knowledge pass quarantines that knowledge. Knowledge on other objects stays served. Releasing the quarantine makes the object readable again but does not restore a quarantined knowledge item; propose a new revision on the released object and have it reviewed.
