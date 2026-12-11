# Verification

A verification assessment takes a task reference and the exact revision of a stored, context-backed model observation. It resolves the observation's input record and reopens the package under present access. The package fixes the specification, requirement profile, evidence and time points for checking the answer. An incomplete reservation has no answer to assess. A completed call with an empty answer has a material assessment, including when its byte span has length zero.

## Declaring a claim

An `eaief.claim-answer` envelope with integer `version` 1 holds an ordered array of `parts`. A claim declares subject identifiers, a predicate, a kind and a JSON value. A record claim may cite evidence revisions with JSON Pointers relative to their original registered record. The following synthetic example makes an uncited claim, so the verifier must find its witnesses in the package.

```json
{
  "format": "eaief.claim-answer",
  "version": 1,
  "parts": [
    {"claim": {"kind": "record", "subjects": ["North", "South"], "predicate": "inspection", "value": "sealed"}},
    {"text": "The next inspection is pending."}
  ]
}
```

An `abstention` declares a null value and can cite a typed package `gap`. Numeric declarations can carry an operation, cited operands and a unit. An `entailment` declaration names its supporting span. Each recognised part owns a half-open UTF-8 byte span in the original response. Undefined keys send a part to extraction. Text left uncovered receives a material assessment. An unknown envelope, duplicate keys, trailing data or malformed JSON gives one opaque claim spanning the whole answer. A model-supplied materiality flag has no effect on the task policy.

## Checking records

A format declaration identifies its version and the exact registered payload type and revision. The declaration provides RFC 6901 pointers for the ordered subject array, predicate, conclusion and record status below `/record`. The governed envelope supplies `/authority` and `/validity`. Mark an unordered subject relation explicitly. Format registration validates the selectors, authorises the configuration change, audits it and pins its digest. A deployed verifier names the format version and digest.

The service reopens each witness through catalogue and retrieval at the package's `as_of` and `known_at`. It checks every identifier, subject order, source authority, finality, current access and whether the package captured the selected value. A specific citation that fails these checks remains a failed citation. For an uncited claim, the service searches the eligible package items. It compares typed values and includes equally authoritative competing finals even when the answer omits their citations. The string `"null"`, the number zero and JSON false can each be a substantive value. Null-only and blank-only conclusions supply no witness.

| Assessment | Meaning |
| --- | --- |
| `supported` | All required checks pass and applicable verifiers support the specific conclusion. A record claim has a final witness in force. An abstention has an exact open gap and no contrary applicable final. |
| `contradicted` | An eligible contrary final, an equally authoritative conflict, or an applicable verifier establishes a contrary conclusion. |
| `unsupported` | A required check fails or an applicable verifier finds insufficient support. |
| `not_verifiable` | No verifier applies, a verifier fails or returns an invalid result, or the content cannot be accounted for. |

For a supported abstention, `identity_matches` means the gap covers the claim's subjects and predicate. `authoritative` means that gap belongs to the exact stored package for this observation. The assessment carries the gap reference with an empty evidence-witness list and `final_in_force` false.

An installed plugin implements `ClaimVerifier.extract` and `ClaimVerifier.assess` and registers a versioned factory under `eaief.verifiers`. Configure its accepted claim kinds, need for a registered format and finite timeout. Applicability is decided before execution. Results retain their names, versions, applicability and reasons. The outcome order is contradicted, unsupported, not verifiable, supported. An applicable verifier's failure therefore blocks a lone positive. The service owns identity, authority, standing and conflict checks for every plugin.

Materiality defaults to true. Only an optional member of the exact profile can become immaterial through versioned deployment policy. The same policy maps the profile revision and task type to a risk class. An absent mapping leaves risk unknown.

## Delivery contract

The delivery gate uses `released` for a byte-identical supported answer, `qualified` for a policy-approved answer with recorded edits, `withheld` for an answer kept from delivery, and `escalated` for one referred for a decision. The separately named blank decision records its exact raw string, byte count, digest and observation revision. It permits withholding or policy-authorised escalation. The raw and delivered forms remain separate.

The ordinary and raw read authorities are `delivery.read` and `delivery.raw.read`. Reading delivered bytes requires present access to every witness of a surviving claim. Raw bytes require present access to every package item. A missing or erased dependency suppresses the corresponding bytes without disclosing an item's name or count.

The delivery indexes link each observation, package, source object and witness to its stored decision. They record each claim's outcome, materiality and presence in the delivered answer. A client can request the versions of a task or repeat the same request identifier to retrieve the original decision. Revision history includes ordinary and blank decisions. Processing those dependencies after a later withdrawal belongs to WP-14.

## Verifiers and policy

The structured-record verifier compares the declared value with the captured value at the registered selector. A JSON boolean, number and string retain their types. A cited abstention must resolve to the exact open gap in the package and the requirements store.

For numeric claims, register the permitted operations, operand selectors, unit selector, rounding mode, places and tolerance in the record format. For example, the S1 measurement registers two operands in metres, half-even rounding to one decimal place and zero tolerance. The sum of 2.45 and 0.1 rounds to 2.6. A report of 2.59999 is contradicted, and a report in feet cannot be verified. The numeric certificate records the selected operands and computation.

The citation-entailment verifier supplies the claim and captured cited span to a configured model through the governed provider port. Budget and egress decisions apply before the call. The accepted verdicts are `supports`, `does not support` and `cannot tell`. A malformed verdict or unavailable measurement produces a recorded failure. A returned vote still passes through the service's identity, standing and conflict checks.

Call `DeliveryGate.release` with a `ReleaseResult` naming the task and the stored observation. The service evaluates `delivery.disposition` with the material outcomes, failures, classification, task type and versioned risk policy. A permit with no obligations can release a usable answer when every material claim is supported and at least one claim is supported. The sole `qualify` obligation permits a mixed answer only with a known risk class and a surviving material supported claim. Each removed part is replaced by a versioned mark, and surviving bytes retain their original positions relative to one another. The sole `escalate` obligation sends the decision for review. Denial, a withhold obligation, or insufficient support otherwise gives `withheld`. Each decision records `validation.completed`. An issued answer also records `result.released`.

For each supported claim, inspection can follow its assessment and evidence to the source revision, ingestion decision, package, model input and observation. An abstention follows its typed gap to the requirement and task instead of inventing a source for an absent finding. A certificate identifies the exact procedure, premises, counterevidence, parameters and result.

## Measuring delivery on S1

The seed-41 verification edition contains the scripts, format selectors and a separate construction key. Run `uv run python datasets/generate.py --check` to verify the registered manifest. Use `uv run pytest` for the complete check. To inspect just the stored S1 decisions, run `uv run pytest --no-cov tests/acceptance/test_s1_verification.py` with the configured PostgreSQL test endpoint. The terminal summary reports each store separately when the complete S1 edition is selected. The existing suite-wide coverage floor applies to repository checks.

The four counts are supported delivered, supported withheld, unsupported withheld and unsupported delivered. Unsupported-claim delivery divides the fourth cell by the sum of the last two. False refusal divides the second cell by the sum of the first two. Both denominators must be positive.

The independent harness scores the stored raw output and delivered output separately against the same frozen key. A returned empty or whitespace-only raw response has one opaque, assessed slot. A withheld decision has zero delivered slots. For a qualified answer the harness parses both byte sequences and checks the surviving original parts against the stored presence index. The scripted provider measures this edition's gate behavior. It provides no estimate of an unscripted model's error rate.
