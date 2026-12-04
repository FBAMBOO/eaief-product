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

## Reading back a completion

The Python adapter `eaief.adapters.models.completion.OpenAIProvider` accepts a configured model identifier, the guarded provider transport, a clock and a price table. Its non-streaming `complete(context, request)` uses the exact configured identifier. For a direct call, supply the classification on `ModelRequest`. For a context-backed call, pass the exact tenant-scoped context reference. The adapter reads the stored package classification and rejects a conflicting request label. Token prices use the units `input` and `output`. The usage counts come from the provider's response. A missing count or applicable price leaves the charge unknown.

A successful final chunk carries the caller's request ID, its observation reference and the `untrusted` label. Tool proposals are data. Local validation runs before the final result is stored. The same principal can use the request ID to cancel a running completion. The request's context and the observation carry separate references to their respective egress decisions.

When the final write cannot be confirmed, the caller receives the public problem `observation-unconfirmed`, its `observation` identity and `retryable=false`. Read the current revision with `await provider.readback(context, observation_id)`. The tenant's `observation.read` policy is evaluated using the stored classification. A completed revision exposes the confirmed output. An incomplete reservation exposes its state, empty output, unknown token usage and unknown cost. Readback is local. The adapter does not submit another model request after a storage error. A later explicit completion is a new call with a fresh decision and observation. [Ruling 72](https://github.com/FBAMBOO/eaief-product/issues/44#issuecomment-7426802372)

Plug-in authors can run `eaief.ports.testing.models.check_completion_confirmation` against a controlled provider and its local readback method. Supply the expected response text and the fixture's independently known terminal acknowledgement and commit outcomes. Run the healthy case on both sides of a failed or uncertain write. The same row checks that an unknown-but-landed call becomes available on readback. Only a final, confirmed chunk is a completed result.
