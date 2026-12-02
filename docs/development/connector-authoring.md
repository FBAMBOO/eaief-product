# Authoring source connectors and parsers

Publish a callable factory in the `eaief.sources` or `eaief.parsers` distribution entry-point group. The entry-point name must match the factory's `manifest.name`. Set its manifest port to `SourceConnector` or `Parser`, declare a PEP 440 version, unique capabilities and a Draft 2020-12 configuration schema. The kernel discovers the group with `discover_plugins`. Validate runtime configuration in the factory. A caller can invoke a factory independently of a configuration form. [Plugin discovery](../../src/eaief/kernel/plugins.py)

A source implements the asynchronous `SourceConnector` operations. `snapshot` identifies a source view. `discover`, `fetch` and `search` take an explicit snapshot reference. `change_feed` and `tombstones` take the last committed source cursor. Return records using `SourceRecord.from_bytes` and preserve exact locators. Check the caller, source scope and snapshot for each operation, including re-fetch. A connector supplies observations and operational capabilities. Authority assignment and the classification ceiling belong to the administrative registry. WP-05's durable change feed, source service and behavioral connector kit remain open in issue 15. [Source port](../../src/eaief/ports/adapters.py) · [Acceptance rulings](https://github.com/FBAMBOO/eaief-product/issues/15)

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
