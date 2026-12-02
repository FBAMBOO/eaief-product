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

Each scenario has a manifest of file hashes, generator version, seed and scope, plus a separate answer key. S1's `corpus/` contains source documents. The answer key identifies the required pair, authority, predicate and final status for case 041 and its supported control. S2 contains three executable SQLite SQL dumps. Load each dump into a separate database using `sqlite3.Connection.executescript`. SQL dumps are the portable dataset bytes. SQLite creates its native storage files at use time. Keep answer keys outside the documents being ingested. [Generator](../../datasets/generate.py)
