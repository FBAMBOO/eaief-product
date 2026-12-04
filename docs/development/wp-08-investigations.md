# WP-08 investigations

## Identifying a local estimate

At `fbfd74b`, parsing a `TokenUsage` with an estimator identifier failed with `InvalidValue` for an extra field. Parsing the same estimate without its source succeeded. For a new local estimate the consumer needs both the figure and its origin. A historical record must still decode to the same wire bytes.

The GitHub search at the point of failure covered “tiktoken mergeable ranks byte pair token count”. The reference algorithm encodes text into bytes before merging by rank. Its tests round-trip byte sequences and exercise Unicode surrogates. The bound here counts the input bytes before any merges and names that algorithm. Provider framing and vocabulary-specific normalization fall outside it. [tiktoken 0.14.0 encoder](https://github.com/openai/tiktoken/blob/4e71bbe0c078468e00fefbf94b39849389f346e5/tiktoken/_educational.py) · [Encoding tests](https://github.com/openai/tiktoken/blob/4e71bbe0c078468e00fefbf94b39849389f346e5/tests/test_encoding.py)

The parallel containment search covered “Hugging Face tokenizers from_file from_buffer local no network truncation tests”. Hugging Face exposes separate local-file, byte-buffer and hub-loading APIs. Its Python tests exercise local serialization and deserialization. tiktoken's loader also distinguishes files from remote URLs, so a tokenizer name alone cannot establish that first use stays offline. The built-in byte bound and unavailable method require no vocabulary. A cold interpreter test observes name-resolution and socket-connection attempts during import and first use. It covers these two adapters. [Hugging Face tokenizers 0.23.3 bindings](https://github.com/huggingface/tokenizers/blob/301277072263fb3830eb66eec7e47adadf76f1dc/bindings/python/src/tokenizer.rs) · [Binding tests](https://github.com/huggingface/tokenizers/blob/301277072263fb3830eb66eec7e47adadf76f1dc/bindings/python/tests/bindings/test_tokenizer.py) · [tiktoken loader](https://github.com/openai/tiktoken/blob/4e71bbe0c078468e00fefbf94b39849389f346e5/tiktoken/load.py)

| Raw input | Base outcome | Candidate outcome |
|---|---|---|
| Estimate 11 with estimator `utf8-byte-bound` | Refused as an extra field | Delivered as a named estimate |
| Historical estimate 11 without an estimator | Delivered | Same serialized record |
| Unknown count with JSON `null` | Delivered | Same serialized record |
| Unknown count with numeric zero | Refused | Refused |

The independent truncation example uses the English text `Café 📚.`. The raw estimate is 11 bytes. At budget 8 the delivered prefix is `"Café "`. The kit checks both the measurement and delivered text. The change was adopted because it preserves old inputs and keeps local estimates distinguishable from provider measurements.

The legacy context trial invoked a pinned native executable and retained the identity used to tokenize the prepared text. WP-08 carries forward explicit provenance and local measurement. The byte bound works without the legacy executable, host paths or weights. [Legacy context tokenizer](../../legacy/tests/context/native_model.py) · [Legacy retokenization trial](../../legacy/ops/retokenize_order_matrix_040.py)

## Optional dependency licence review

On the unchanged base the dependency gate passed for 55 distributions. A scratch resolution with only the `litellm==1.112.1` extra added produced 97. The unmodified gate withheld the candidate on 11 shipped entries. An exact-release review of eight sets of permissive notices left three requiring the Architect's decision. Ruling 69 approved the listed expressions for unmodified PyPI distributions reached exclusively through the optional LiteLLM dependency. The original locks, gate outputs, dependency paths, release notice digests, source searches and 35 passing licence controls are in the preflight archive recorded on the PR. [Ruling 69](https://github.com/FBAMBOO/eaief-product/issues/44#issuecomment-7421824905)

The five locked Linux and Windows wheels of the base distribution `litellm==1.112.1` matched their PyPI SHA-256 digests. The root notice reserves the `litellm/enterprise/` directory for separate terms. No wheel contained that directory or a relocated enterprise package. The archive records wheel names, member counts, checksums and the digest of the governing notice. The three scoped exceptions cite the Architect's decision on this pull request. The `python-dateutil` distribution includes both Apache-2.0 and BSD-3-Clause material. The `tokenizers==0.23.3` wheel contains no licence file. Its sdist and same-version tagged source provide the Apache-2.0 text. [Architect's decision](https://github.com/FBAMBOO/eaief-product/pull/45#issuecomment-7422643267) · [Tokenizers tagged licence](https://github.com/huggingface/tokenizers/blob/v0.23.3/LICENSE)
