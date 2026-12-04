# Model providers and token accounting

## Local text counts

Use `Utf8ByteBound` when the configured model tokenizes plain text as UTF-8 bytes with optional merges. Each byte contributes one to the estimate. A byte-level tokenizer can merge several bytes into a token. Message framing, tool definitions, special tokens and provider-specific normalization can add tokens outside this bound. The estimator applies only to the exact text passed to it.

```python
from eaief.adapters.models.tokenizers import Utf8ByteBound

tokenizer = Utf8ByteBound()
usage = await tokenizer.count(context, "Café")
# usage.basis == "estimated", usage.count == 5, usage.estimator == "utf8-byte-bound"
prefix = await tokenizer.truncate(context, "Café", 4)
# prefix == "Caf"
```

`truncate` returns the longest prefix that fits and preserves the original whitespace and Unicode spelling. The prefix ends at a complete Unicode scalar. A negative or non-integer budget and an unpaired surrogate raise `InvalidValue`.

Use `UnknownTokenizer` when there is no local counting method. Its count has `basis="unknown"` and `count=None`, including for empty text. It returns an empty prefix for a zero budget or empty input. For other truncations it raises `InvalidValue` because it cannot establish a bound. Both implementations run locally from their first call.

Counts reported by the provider for the current call use `basis="actual"`. Local computations use `basis="estimated"` and identify their estimator. Earlier stored estimates without an estimator retain their original representation. An unknown count carries JSON `null`.

## Dated token prices

`PriceTable` takes a sequence of `TokenPrice` rows. Each row identifies the configured model, the first date it applies, the currency and a decimal rate per token for each billing category. Supply rates as `Decimal` values constructed from strings. For a given model and day, the latest applicable row determines the charge. Two rows for the same model and effective date are refused.

Pass each category's labelled `TokenUsage` to `charge`. A locally estimated category makes the charge an estimate. A missing rate row, a missing required count or a previous potentially billed attempt with unreported usage produces an unknown amount. The wire value for an unknown amount is `null`. A known amount retains its decimal digits, currency and effective date.

## Testing a tokenizer plug-in

Supply an independent example to the public `tokenizer_kit`. For a known method, give the exact raw count including its basis and estimator, a smaller positive budget, and the expected text prefix. For the unavailable method, give an unknown count and `prefix=None`.

```python
from eaief.model import TokenUsage
from eaief.ports.testing import TokenizerExample, tokenizer_kit

example = TokenizerExample(
    text="Café",
    usage=TokenUsage(basis="estimated", count=5, estimator="utf8-byte-bound"),
    maximum=4,
    prefix="Caf",
)
await tokenizer_kit.check_behaviour(tokenizer, context, example)
```

The kit exercises the async port, negative and zero budgets, truncation within a positive budget, the full-text boundary, and the original count after a refusal. For a preconfigured vocabulary, test loading and first use with name resolution and outbound connections disabled.

## Reference embedder

The `deterministic` entry in `eaief.embedders` constructs the WP-07 local feature-hash embedder. Give each space a name and an integer dimension from 1 through 16,000. Callers that use the existing class directly get identical vectors for the same inputs and settings.

```python
from eaief.kernel.plugins import discover_plugins

registration = discover_plugins("eaief.embedders")["deterministic"]
embedder = registration.factory({"name": "Workshop reference space", "dimension": 128})
```
