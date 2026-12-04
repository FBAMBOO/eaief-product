# Tenant identities and API keys

Provision from a trusted installation or operator process. Construct `Identity(enforcement)` from `eaief.services.admin`. Generate separate `ten` and `pri` identifiers with the kernel `IdGenerator`. Use them as the tenant and principal on the initial `RequestContext`.

Generate the credential in the calling process. Retain its full value securely before sending the public registration, so that the same request can be recovered after a process or transport failure.

```python
from eaief.services.admin import generate_key

candidate = generate_key()
credential = candidate.take()  # Transfer once to the caller's credential store.
registration = candidate.registration
initial = await identity.bootstrap(
    ctx, tenant_name="Workshop", principal_name="First curator", registration=registration
)
assert initial.key.identifier == candidate.identifier
```

Bootstrap atomically creates the tenant, administrator principal, enabled role, initial verifier, default policy activation and chained provisioning record. Retain the request ID, names, role and registration for replay. A matching request returns the same public identifiers. A bootstrap record written before caller-held registration has no request binding, so replaying the original founder, names and role without a registration still returns only the public key identifier. Conflicting provisioning fails. Bootstrap requires direct operator trust.

The library generates a canonical UUIDv7 `key_` identifier and 32 random bytes using the system CSPRNG. The complete credential is the identifier, a dot and the URL-safe suffix. The verifier is the lowercase 64-hex-character SHA-256 of that complete string. New issuance, rotation, bootstrap and recovery accept `KeyRegistration(identifier, verifier)`. The server validates their format and refuses a collision without overwriting a key. It never receives the secret during registration and cannot verify its entropy. Callers implementing another generator must use a cryptographically secure random source with at least 256 bits of entropy and retain the matching secret. The service stores the verifier with the owner, status and expiry. The receipt holds the public ID. Only the caller decides how to store the secret and when to delete it.

Authenticate with the public tenant identifier, the key as a `SecretStr`, and explicit `purpose`, `request_id`, `trace_id` and `control_mode`. The resulting `RequestContext` carries the live principal, roles and attributes. All credential refusals return the same 401 problem. Authentication compares digests in constant time and checks tenant, key, principal and role state for every request.

| Administrative method | Effect |
| --- | --- |
| `set_role(ctx, tenant_ref, name, enabled)` | Create or change a tenant role. Disabling it immediately removes its authority. |
| `create_principal(ctx, principal_ref, name, roles, attributes)` | Create a principal with an application-assigned `pri_` identifier and enabled roles. |
| `assign_roles(ctx, principal_ref, roles)` | Replace memberships by creating a principal revision. Supply the current revision to detect concurrent edits. |
| `issue_key(ctx, principal_ref, registration=..., expires=...)` | Issue a key for an enabled principal. Supply an aware expiry instant or omit it for a non-expiring key. |
| `rotate_key(ctx, key_ref, registration=..., expires=...)` | Revoke the previous key and issue its replacement atomically. |
| `revoke_key(ctx, key_ref)` | Permanently revoke the key. The next authentication fails. |
| `set_enabled(ctx, ref, enabled)` | Enable or disable a tenant, principal or key. A revoked key cannot be re-enabled. |

Use `Ref("other_registered", identifier, revision, tenant)` for these resources. A tenant resource carries its own identifier as its tenant. After bootstrap every administrative mutation authorises the current principal through the active bundle. Mutations use `ctx.request_id` for idempotency, scoped to the actor and tenant. Use a fresh identifier for each distinct command and reuse it only to replay the same command. A repeated issuance or rotation returns the original public key identifier. Recover lost secret material by an authorised rotation. The active bundle can delegate individual operations to named roles. A change that would deny the same caller that operation raises a 409 conflict and records the refusal. Pass `acknowledge_lockout=True` to explicitly accept loss of authority. A registration binds the request to the public identifier, verifier and issuance arguments. Repeating it with changed inputs raises a conflict. Current authorization is checked on every administrative attempt. Only the original change has a committed-change audit. A receipt confirms the historical registration. Authentication still checks present expiry, revocation and authority.

Before final commit starts, expiry rolls back the staged change and returns the 504 problem `operation-timeout`. Once final commit starts, expiry returns the distinct 504 problem `commit-outcome-unknown`. Repeat the same request with the original registration. When rotating your own credential, use the retained replacement if it authenticates. If the old key still authenticates, use it to repeat. The service never re-enables a revoked key. Existing verifiers and their original expiry dates stay valid. For an old receipt created before caller-held registration, an authorized lookup with its original arguments and no registration returns the public identifier. Fresh issuance requires a registration.

The self-check evaluates the caller’s authority under the active policy. Authentication checks credentials separately. The only administrator can revoke or rotate away their last key without acknowledgement, and that key can expire. Rotation issues a replacement that works until it is revoked or expires. If every usable key has been lost, revoked or has expired, use offline recovery to issue a new one.

The `Authenticator` protocol permits another implementation to produce the same context. OIDC and JWKS verification belong to WP-15.

## Offline operator recovery

`Identity.bootstrap(ctx, tenant_name, principal_name, role=..., registration=...)` binds the packaged rules to the supplied role. Its default is `administrator`. The first provisioning stores that choice with the tenant.

An operator with direct access to the migrated database can restore an already bootstrapped tenant. The command re-enables the tenant and recovery role, creates or re-enables the named principal, and registers the operator's prepared key. By default it uses the bootstrap role and keeps the active policy. The recovered principal must be able to install and activate policy under that revision. If this check fails or no active policy is available, recovery returns a 409 conflict and rolls back the attempt.

To choose a different policy, supply `--policy-revision ADDRESS` for an installed content address or `--packaged-policy` for the packaged rules. Choose at most one. Use `--role` to select a recovery role. The same check applies to an explicit choice before any changes commit.

```sh
eaief admin recover --tenant "$TENANT" --principal "$PRINCIPAL" --name "Recovery curator" --request-id "$REQUEST_ID" --key-id "$KEY_ID" --verifier "$VERIFIER"
```

Use `eaief admin prepare-key` locally first. Its output contains the secret and must go directly to the operator's protected credential store. Supply its public identifier and verifier to `recover` for every attempt. Set `EAIEF_DATABASE_URL` in the operator environment or pass `--database`. The first recovery response contains the public `identifier` and policy addresses `revision_before` and `revision_after`. The former is null if the previous binding had no valid address. A replay of a successful request returns only the identifier. Reusing its request ID with a different policy choice or other changed parameters raises a conflict, even when both choices resolve to the same address. The key verifier, selected revision, identity changes and chained `admin.recover` audit record commit together. The audit details include both revision addresses and exclude the key material. The direct-store programmatic entry point is `OfflineRecovery(enforcement).recover(tenant, principal, name, request_id, registration=..., revision=..., packaged_policy=..., role=...)`. Ordinary API keys cannot invoke this capability.
