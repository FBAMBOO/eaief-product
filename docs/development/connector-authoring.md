# Authoring source connectors and parsers

Publish a callable factory in the `eaief.sources` or `eaief.parsers` distribution entry-point group. The entry-point name must match the factory's `manifest.name`. Set its manifest port to `SourceConnector` or `Parser`, declare a PEP 440 version, unique capabilities and a Draft 2020-12 configuration schema. The kernel discovers the group with `discover_plugins`. Validate runtime configuration in the factory. A caller can invoke a factory independently of a configuration form. [Plugin discovery](../../src/eaief/kernel/plugins.py)

A source factory accepts a mapping of public options and returns a callable taking one `SourceBinding`. The registry supplies a trusted tenant and source reference, an injected clock, a source-private snapshot archive and named secret references. Resolve a credential with `await binding.secret(name)` immediately before use. The registry may create a fresh instance for each operation. Keep restart state and pinned bytes in the supplied archive. A third-party distribution can register a new factory under `eaief.sources`. [Runtime binding](../../src/eaief/ports/source_runtime.py)

Implement the asynchronous `SourceConnector` operations. Return the configured entry-point name and the `SourceConnector` port from `describe`. Report read capabilities and snapshot consistency through `capabilities`. The administrator assigns authority and classification. The registry refuses and audits a plug-in that adds an authority assignment to its own manifest, capabilities or returned record. A governed discovery page withholds that record and delivers its valid neighbours. File contents, SQL values, HTTP response headers, page envelopes and record bodies can contain those same words. Treat them as source data. Close acquired resources in `close`. Revocation stops new captures. Existing pinned records remain available through a governed archive read. [Source port](../../src/eaief/ports/adapters.py)

A snapshot names its source revision and immutable view. Discovery and search return bounded pages. `fetch` retrieves the exact bytes at the requested snapshot and locator. Represent arbitrary octets with `SourceRecord.from_bytes`. For the built-ins, `FeedPosition(before, after).encode()` starts the difference between two snapshot IDs. Use `None` for the initial baseline. A change page supplies `next_cursor` when further changes exist. Each deletion supplies its own `Tombstone.position`. Use the last processed position to resume the deletion stream on the same pair. An empty page ends that stream. Older wire tombstones retain their digest and omit the position. [Change position](../../src/eaief/ports/source_runtime.py)

Run `source_connector_kit.check_behaviour(adapter, context, SourceExample(source, first, second, advance))`. The two mappings contain independently expected locator/byte pairs. Provide at least one changed item and two deletions. The async `advance` callback changes the fixture and returns its connector for the second view. The kit checks re-fetch of the original bytes, paging, lexical search, ACLs, wrong-tenant and invalid-locator refusals, change and deletion replay, and revocation. Use a disposable source. [Conformance cases](../../src/eaief/ports/testing/sources.py)

A parser implements asynchronous `supports(context, media_type)` and `parse(context, record)`. Return `TextSegment` objects referenced against the original record. Raise a redacted `InvalidValue` on content refusal. Supply the parser kit with a valid document and independently derived locators, a malformed document of the same media type and a document of an unsupported media type. It checks the positive control after each refusal and validates the asynchronous surface.

```python
from eaief.model import TextSegment
from eaief.ports.testing import ParserExample, parser_kit


async def check_plugin(adapter, ctx, valid, malformed, unsupported):
    sample = ParserExample(
        supported=valid,
        expected=(TextSegment(locator="line:1", text="Sealed sample"),),
        malformed=malformed,
        unsupported=unsupported,
    )
    await parser_kit.check_behaviour(adapter, ctx, sample)
```

The kit runs without pytest or Hypothesis. Keep test fixtures in the plugin's own distribution or checkout. Source content and annotations must preserve the untrusted marking when consumed downstream. [Supported parsers and configuration](../user/source-inputs.md)

## Publishing a manifest

The built-ins use the manifest archive supplied by the registry. For a standalone binding, pass a manifest-capable archive as `archive`, or supply the optional `manifests` argument alongside an existing connector archive. A capture stages a bounded inventory of locators and measured bytes. Each accepted entry supplies its original media type, observed size, SHA-256 address and connector metadata. HTTP stores page validators separately and attaches a page identity to each entry, including a refusal. A conditional 304 reuses the entries for that page.

A refused `SourceRecord` carries an optional `refusal`. Inspect its reason, observed size and content digest before parsing. `raw_bytes()` raises on a refused record. A valid empty file still yields zero bytes. Omit the digest when the complete bytes were unavailable. Store no oversized bytes. File and Git adapters can refuse an oversized record from its measured size before opening the content. A row or response record already received in full can have a digest even when its bytes are discarded.

The manifest writer publishes tenant-scoped blobs before opening the manifest transaction. The transaction checks the current source revision and preceding snapshot, then writes entries, page state, the header and the latest pointer together. A competing capture that advanced the pointer causes a conflict. The built-in factories select archived fetch. Their governed fetch reads the lifecycle pointer, the one requested entry and its verified blob without opening the live source. A third-party factory can retain its own fetch implementation and its returned fields remain subject to registry checks. [Manifest storage](../../src/eaief/services/sources/archive.py)

## Feeding the ingestion service

The runner pins `snapshot()`, reads `change_feed` and then `tombstones` over the same pair of snapshots. Begin each stream at `FeedPosition(previous_snapshot_id, pinned_snapshot_id)`. Changes supply the next position after their last returned locator. Each tombstone identifies its own locator in that same pair. Use increasing binary locator order and a bounded page size. A short deletion page is final. The worker commits revisions, withdrawals, quarantine outcomes, refusal audits, outbox notices and the new cursor in the same tenant transaction.

Publish one manifest entry for every observation through the source binding. The worker checks each feed record against its registered snapshot, exact locator, media, refusal and measured bytes. A deletion must exist in the earlier manifest and be absent from the pinned one. Old records establish tenant and source identity through the snapshot. A connector may also set the defaulted `SourceRecord.tenant` and `source` fields explicitly. They must agree with the pinned identity. An optional `classification` declares the record's own level. Put immutable classification and ACL assertions in entry metadata under `classification` and `acl` so pinned fetch and ingestion agree. The tenant's policy lattice determines which levels the source ceiling admits. Use the source ceiling for an unclassified observation. Fields in the document itself remain data.

The `ingestion` key of registration configuration belongs to the service. Connector factories receive their own options. A parser advertises the MIME types it supports and returns complete `TextSegment` values. Duplicate locators, missing trust or output above the configured bounds prevent delivery. Parser diagnostics and connector exception messages are excluded from stored quarantine reasons. A pinned fetch and a byte digest provide an independent control for new connector tests.

Return the current published snapshot from the connector. Before committing a new cursor the worker reads the source's pinned header, checks its snapshot declaration when present, and verifies the latest pointer. A concurrent publication can require a new run. A connector returning an unpublished identifier receives an audited refusal even if it reports empty feeds.
