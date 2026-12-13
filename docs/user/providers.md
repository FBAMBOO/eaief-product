# Model providers and token accounting

## When an invocation counts

`eaief.model.invoked.v1` means **booked as sent**. The first incomplete
observation, its input and this notice commit together before transport.
The notice references the input, the egress decision and any budget holds.
It cannot establish that the provider received the request. Read the latest
observation for the outcome. Denials and refusals before booking emit no
notice. Retries on the same observation and settlement add none.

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

## Configure a provider

The composition root binds a provider to a tenant destination, a clock, an effective price table, a policy enforcement service and durable storage. Supply the full operation URL in deployment configuration. Create a separate binding for each operation URL, including the embeddings endpoint. The secret reference names a credential held by a secrets provider. The adapter resolves it after permission has been durably confirmed on each attempt.

```python
from eaief.adapters.http import Limits
from eaief.adapters.models.retries import RetryPolicy
from eaief.adapters.providers import ProviderBinding, ProviderPost
from eaief.kernel.plugins import discover_plugins

transport = ProviderPost(
    settings.operation_url,
    destination_ref,
    Limits(
        connect=settings.connect,
        first_byte=settings.first_byte,
        read=settings.between_fragments,
        total=settings.total,
    ),
    store=store,
    egress=enforcement,
    private_addresses=frozenset(settings.allowed_private_addresses),
    allow_http=settings.allow_plain_http,
    ca_file=settings.ca_bundle,
    credential=settings.secret_reference,
    secrets=secret_providers,
    retries=RetryPolicy(settings.retry_count, settings.initial_delay, settings.max_delay),
)
binding = ProviderBinding(transport, clock, prices, tokenizer=tokenizer)
factory = discover_plugins("eaief.models")[settings.provider].factory
provider = factory(settings.provider_options)(binding)
manifest = await provider.capabilities(context)
```

The CA bundle, private addresses and eligibility for plain HTTP must be explicitly configured. Each request uses one fixed destination. Redirects stop there. Proxy variables, environment CA paths and credentials embedded in URLs are unsupported. Missing policy, unknown classification or an unconfirmed reservation prevents DNS resolution and connection. The adapter checks the configured model and requested features before asking for permission.

| Registration | Public options and operation |
| --- | --- |
| `eaief.models / openai-compatible` | Set `model` and optionally `features` with booleans for `streaming`, `structured_output` and `tools`. Use a Chat Completions endpoint. The transport applies bearer authentication when a credential is bound. |
| `eaief.models / anthropic` | Supply `model`, the explicit ISO date in `protocol_version`, and positive `max_tokens` in addition to any feature limits. Use a Messages endpoint. The adapter sends the configured date in `anthropic-version` and resolves the secret for `x-api-key`. Initial system messages become system text blocks. A tool-result turn requires an identifier outside the current text-only input contract. |
| `eaief.models / litellm` | Install the `litellm` extra, set `model` and bind the configured native Ollama chat endpoint and the prepared translator. The pinned SDK translates requests and native replies, including newline-delimited streaming messages. EAIEF sends the translated body, supplies bearer authentication when configured, and validates the result. |
| `eaief.models / scripted` | Supply `model` and a versioned `script`. Bind local `JournalAccess(store, enforcement, destination_ref)` from `eaief.adapters.providers`. The same policy and journal apply to local execution. |
| `eaief.embedders / openai-compatible` | Set `model` and expected integer `dimension`. Bind the embeddings URL, a trusted query-classification function and, for stored segments, a governed segment reader on `ProviderBinding`. The adapter validates vector indices, count, dimension and finite components. |
| `eaief.embedders / deterministic` | Supply `name` and `dimension` as in the reference example above. This local embedder is the default for deterministic retrieval tests. |

Prepare the optional LiteLLM translator during application startup with a finite startup timeout. The application owns the worker, its pipes and its temporary directory. The worker imports the pinned SDK offline. Its startup input contains no endpoint, credential or provider request.

```python
from dataclasses import replace

from eaief.adapters.models.litellm import prepare_litellm

async with prepare_litellm(
    settings.sdk_startup_seconds, frame_timeout=settings.translation_seconds
) as converter:
    ready = replace(binding, litellm_converter=converter)
    provider = discover_plugins("eaief.models")["litellm"].factory(settings.provider_options)(ready)
    result = await provider.complete(context, request)
```

The extra implements only native Ollama chat, including completion, streaming, offered tools and structured output. Other LiteLLM provider protocols are unavailable through this adapter. The request check accepts the exact native body produced by the pinned SDK. Moving the pin requires rerunning the constructed exchanges and checking the native request shape. A changed upstream translation can require updates to those exchanges and the request check.

A missing extra or unbound worker yields an unavailable capability and a configuration error on use. A caller that cancels or reaches its deadline stops waiting immediately. The worker finishes or drains that caller's own frame before admitting the next exchange. Set a positive finite `frame_timeout` to bound each pipe exchange independently. It defaults to the startup timeout. A dead worker or an exchange that exceeds that bound yields `translator-unavailable` and an empty capability manifest. Prepare and bind a replacement in the same application. Native terminal messages require an explicit stop reason. A proposed tool retains its provider-supplied call ID. When the provider omits it, the adapter supplies a local positional ID for the caller. [Native Ollama chat](https://docs.ollama.com/api/chat) · [Native streaming](https://docs.ollama.com/api/streaming)

## Delivery, observation and readback

For completion, supply the classification on a direct `ModelRequest`, or its tenant-scoped context package reference. A conflicting classification is refused. The input record preserves the exact observable completion input. Embedding records retain the operation, input digests and available object or retrieval-plan references. They contain no copy of segment or query text. Classified segment batches retain input order. A withheld or missing item has an unavailable vector, while permitted items can still be embedded. The ordinary all-vectors port refuses a partial result. Retrieval reports vector availability explicitly.

Before sending, the adapter fixes one observation identity and commits the egress decision, input record and incomplete reservation together. Each retry obtains its own decision under that identity. The terminal observation records the adapter, configured and reported model where available, decision and input references, result or refusal, attempts, timing, usage and cost. The completed embedding observation holds the confirmed vector output. Token counts retain their source labels. Anthropic reports cache reads and writes separately from ordinary input. If a response includes cached tokens, the adapter includes reported cache tokens in the input count and leaves the charge unknown because this tariff has no cache-duration categories.

Streaming fragments are untrusted and unvalidated. The confirmed final chunk carries the validation verdict. Buffer fragments if your application needs a complete result. The adapter validates structured outputs and tool arguments locally. Successful tool proposals are data that the caller may inspect. A refusal or invalid response yields a typed problem. Error bodies and credential material are excluded from public diagnostics.

When a credential is configured, the response check covers its literal value and JSON string escaping in field names, values and assembled text. An uninspectable response or fragment contributes no raw evidence to the error or observation. A checked, harmless schema failure can retain its original text. Stream fragments are delivered in their original spelling. The adapter buffers a trailing prefix of the credential, including mixed literal and JSON-escaped characters, or an unfinished escape. The next fragment releases the buffered text as soon as it rules out a match. A harmless prefix still pending at the terminal frame is delivered in the validated final chunk. Inspection checks the literal text and up to eight rounds of JSON string unescaping. A complete escape still unresolved after eight rounds causes the reply to be withheld. This guarantee covers JSON escaping only. Base64, percent-encoding and character entities are outside its scope.

If a terminal write fails or its outcome is unknown, the caller gets `observation-unconfirmed`, its observation identity and `retryable=false`. A completion releases no output, a stream releases no final chunk, and an embedding releases no vectors. The adapter never replays the provider request to resolve an uncertain write. Use `await provider.readback(context, observation_id)` or the embedder's equivalent. The tenant's `observation.read` policy governs this local read. A landed write returns its completed observation. Otherwise the visible reservation remains incomplete with unknown usage and cost. A later explicit request creates a new decision and observation. [Ruling 72](https://github.com/FBAMBOO/eaief-product/issues/44#issuecomment-7426802372)

A caller that holds an ordinary tenant read transaction while requesting an embedding can receive a bounded refusal when the observation needs the writer. Open the outer retrieval read with `async with retrieval_snapshot(store, context) as unit` from `eaief.ports.index_storage`. This gives retrieval a consistent view while allowing the separately journalled embedding call. [Ruling 73](https://github.com/FBAMBOO/eaief-product/issues/32#issuecomment-7429140926)

## Retries, timeouts and cancellation

Configure a retry count, initial and maximum backoff, and separate limits for opening a connection, receiving the first byte, silence between response fragments and the entire call. Delays use exponential backoff with jitter. A valid `Retry-After` sets the minimum wait. A wait that cannot fit the remaining total budget ends the attempt. Each new attempt requires a fresh, committed decision. Once the caller has received a streaming fragment, interruption leaves the accepted prefix incomplete. The adapter never transparently repeats that stream.

The OpenAI-compatible chat, embedding and native Ollama transports retry HTTP 500, 502, 503 and 504, and 429 only with `error.code = "rate_limit_exceeded"`. Messages also accepts 529. A Messages 429 requires `error.type = "rate_limit_error"`. If `error.details` is present it must be an object with no `error_code` field. The documented spend-cap value `error.details.error_code = "enforced_spend_limit_reached"` ends the call. An unrecognised `error.code` also ends it. Permanent quota, malformed or ambiguous 429 responses, authentication failures, content refusals, invalid output and policy denials end the call. References were read on 2026-12-05. [OpenAI error codes](https://platform.openai.com/docs/guides/error-codes) · [Anthropic API errors](https://platform.claude.com/docs/en/api/errors)

Every HTTP provider honours `x-should-retry`. An absent header or a single `true` leaves the status and body rules above in force. A single `false`, an empty or unknown value, or repeated fields stop further attempts. Values are compared case-insensitively after trimming surrounding HTTP spaces and tabs.

The initiating principal can use `await provider.cancel(context, request_id)`. Cancelling the caller also closes an active exchange. The observation identifies cancellation or the timeout phase and preserves the incomplete status of a streamed prefix. A potentially billed attempt with unreported usage leaves aggregate usage and cost unknown.

## Scripted execution and replay

A script lists exact requests and ordered steps under a positive `revision`. Put the same classification, messages, tools, structured schema and streaming mode in the scripted request that the caller will use. The adapter matches the canonical request digest. A missing match raises an error. Steps can emit text and proposed tools, supply labelled usage, inject a delay or record a failure.

```python
script = {
    "revision": 1,
    "exchanges": [
        {
            "request": request.model_dump(mode="json"),
            "steps": [
                {
                    "text": "Four cases.",
                    "completion_tokens": {
                        "basis": "estimated",
                        "count": 3,
                        "estimator": "workshop rule",
                    },
                }
            ],
        }
    ],
}
local = discover_plugins("eaief.models")["scripted"].factory(
    {"model": request.model, "script": script}
)(local_binding)
```

For ordered replay, pass `(ModelRequest, ModelInputRecord, ModelObservation)` triples to `ScriptedExchanges.replay(revision, calls)`, then pass the resulting script to `ScriptedProvider`. The adapter checks the matching input digest, tenant, call order and current authorization to read the observation. Replay can reproduce final content and recorded usage. Stored observations do not preserve original fragment boundaries or timing.

## Conformance and limits

A plug-in registers a factory and its manifest through the `eaief.models` entry-point group. Use `model_provider_kit` from `eaief.ports.testing` with a fixture the plug-in author controls. It checks the async surface, egress, accounting, rejected output, cancellation, confirmed completion and confirmed streaming. Supply independent DNS and connection counters, expected labels and amounts, terminal-write outcomes, and resource counts.

The commercial protocol tests use constructed English Chat Completions and Messages exchanges. Native Ollama tests use constructed chat and streaming exchanges. Live-provider conformance is unverified. The optional Foundation step selects Linux, Python 3.11 and SQLite. Its offline converter applies the pinned SDK’s native request and message transformations. EAIEF owns the destination, transport, retry policy, confirmed observation and price table. The SDK dispatcher, routers, fallbacks, caches, callbacks and price lookup do not participate. Missing native usage stays unknown. The suite-wide guard covers Python networking in pytest processes. The optional Linux probe also monitors native network system calls during a cold SDK import and first translations. [Native Ollama chat](https://docs.ollama.com/api/chat) · [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create) · [OpenAI Chat Completions](https://platform.openai.com/docs/api-reference/chat/create)
