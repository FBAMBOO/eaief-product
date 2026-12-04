# Issue 30 — learning the result of a late administrative commit

A database can commit a change after its caller's five-second administrative deadline. On `58618a4` both a hold just before the driver commit and a hold just after it permitted the write to become durable. The caller received `operation-timeout` in both cases. The activation receipt identified the new epoch. The issuance receipt identified an enabled key whose secret had never reached the caller. On self-rotation the same transaction also revoked the old key. [Original observations](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7380909453) · [Accepted baseline and control definitions](https://github.com/FBAMBOO/eaief-product/issues/30#issuecomment-7408923886)

## Obtaining a usable credential when the response is lost

The earlier investigation covered SQLAlchemy `rel_2_1_9` and AnyIO `4.16.0` on commit and cancellation. The application cannot infer a database rollback from an expired caller deadline. In go-acme/lego `v4.21.0`, the client retains its private key and can resolve the existing account. The registration test exercises that lookup with a fake endpoint. Lego uses asymmetric keys and cannot establish the outcome of an EAIEF database transaction. Here, creation moves to the caller, which submits a public ID and SHA-256 verifier. A matching, authorized replay looks up the committed identifier. [Stage 1 searches](https://github.com/FBAMBOO/eaief-product/issues/30#issuecomment-7398782172) · [lego registration](https://github.com/go-acme/lego/blob/v4.21.0/registration/registar.go) · [lego tests](https://github.com/go-acme/lego/blob/v4.21.0/registration/registar_test.go)

Ruling 52 added self-rotation. A search for an account rollover with a client-held replacement led to Let's Encrypt Boulder `v0.20261201.0`. Its rollover handler checks old and new key proofs before changing the registration. Its valid-rollover test owns the new private key before the update. The same ordering gives an EAIEF caller a usable credential as soon as the old one is revoked. Boulder tests an ACME exchange. EAIEF tests recovery after a real database commit and authenticates the very next request with the replacement. [Rollover implementation](https://github.com/letsencrypt/boulder/blob/v0.20261201.0/wfe2/wfe.go#L2067) · [Rollover tests](https://github.com/letsencrypt/boulder/blob/v0.20261201.0/wfe2/wfe_test.go#L3127)

## Withholding mismatched or unavailable results

AWS Lambda Powertools for Python `v3.15.1` compares a stored payload hash before returning a saved response. Its tests exercise accepted duplicates and a different payload with the same idempotency key. Vault `v1.20.0` demonstrated that one-time wrapping cannot establish that a caller actually retained a response. The read-back in EAIEF binds the tenant and actor, request, operation, target, arguments and public registration. A fresh authorization occurs on each online attempt. A successful match adds no second committed-change entry. [Powertools persistence](https://github.com/aws-powertools/powertools-lambda-python/blob/v3.15.1/aws_lambda_powertools/utilities/idempotency/persistence/base.py) · [Powertools tests](https://github.com/aws-powertools/powertools-lambda-python/blob/v3.15.1/tests/functional/idempotency/_boto3/test_idempotency.py) · [Earlier containment search](https://github.com/FBAMBOO/eaief-product/issues/30#issuecomment-7398782172)

For rollover collisions, Boulder's handler checks an existing registration before the update and handles a concurrent claim during the update. Its negative and positive tests distinguish a key already in use from a valid replacement. EAIEF scopes its lookup to the tenant and uses the existing serialized writer and savepoint. The original credential and the credential using the conflicting ID both remain usable after refusal. Boulder does not cover bearer-verifier storage or EAIEF's authorization audit. [Collision check](https://github.com/letsencrypt/boulder/blob/v0.20261201.0/wfe2/wfe.go#L2131) · [Collision and valid controls](https://github.com/letsencrypt/boulder/blob/v0.20261201.0/wfe2/wfe_test.go#L3182)

## Database and caller controls

Each cell below represents a separate permanent SQLite case and PostgreSQL case. The hold occurs inside final commit on either side of the native driver operation. The controls probe native transaction state and read the committed row, receipt and audit with a separate transaction. Caller observations include the problem type, the repeat receipt and authentication where applicable. The accepted twelve-case baseline archive has SHA-256 `7068177376d369c809d77fb3e1935a208977372aabe56502b2c4f804d0c82af3`. [Ruling 52](https://github.com/FBAMBOO/eaief-product/issues/30#issuecomment-7401752011)

| Operation and schedule | Observed on the baseline | Required outcome covered by the permanent case |
|---|---|---|
| Activation, ordinary | Epoch delivered and confirmed | Same epoch, one committed activation |
| Activation, before or after native commit | Epoch committed, ordinary timeout | Indeterminate outcome, same epoch on repeat |
| Issuance, ordinary | Secret delivered once, authentication succeeded | Caller transfers the secret once, authenticates, repeats for the ID |
| Issuance, before or after native commit | Enabled key, ordinary timeout, repeat gave ID only and caller lacked the secret | Indeterminate outcome, caller authenticates, repeat confirms ID |

The four held activation cases also ran with the same permanent test file on `58618a4`. Their public problem-type assertions failed after the store assertions passed. The four held issuance failures use the recorded old interface. Four ordinary baseline cases are positive controls. PR #37 changed retrieval snapshots between the original baseline and this branch's base `e4445e7`.

| Additional case | Observed on the baseline, both stores | Branch control |
|---|---|---|
| Expiry before final commit | Ordinary timeout, rollback, matching repeat committed once | Same outcome and phase signal |
| Lost successful issuance response | Repeat gave the ID without access to the secret | Caller authenticates with retained key |
| Changed arguments | Changed expiry refused, existing receipt preserved | Changed expiry, public ID or verifier refused, matching registration confirms |
| Registration mismatch and collision | Old interface accepted no public registration | Bad format and collisions refused, previous keys remain usable |
| Late self-rotation | Old key revoked, replacement enabled, ordinary timeout, caller lacked replacement | Old key refused, replacement authenticates and confirms the same request |
| Late bootstrap or offline recovery | One provisioning or recovery committed, ordinary timeout, no secret on replay | Indeterminate outcome, same public ID, caller authenticates, mismatched registration refused |

The existing per-tenant key and receipt records store the verifier and the fingerprint. Legacy receipt-only lookups use their original fingerprints. No database schema revision is needed. Ordinary expiry, rotation, direct-store recovery and existing keys retain their controls. The library can validate a public registration's format. Credential entropy and persistence before submission are obligations of the caller. [Operator and caller contract](../user/identity.md)
