# Tenant identities and API keys

Provision from a trusted installation or operator process. Construct `Identity(enforcement)` from `eaief.services.admin`. Generate separate `ten` and `pri` identifiers with the kernel `IdGenerator`. Use them as the tenant and principal on the initial `RequestContext`.

```python
initial = await identity.bootstrap(ctx, tenant_name="Workshop", principal_name="First curator")
key = initial.key.take()
```

Bootstrap atomically creates the tenant, administrator principal, enabled administrator role, initial key, default policy activation and chained provisioning record. A repeat with the same tenant, founder and display names returns the same identifiers. Secret material is disclosed once. Conflicting provisioning fails. Anyone running bootstrap needs the same trust as the database operator. Keep it outside untrusted service interfaces.

Authenticate with the public tenant identifier, the key as a `SecretStr`, and explicit `purpose`, `request_id`, `trace_id` and `control_mode`. The resulting `RequestContext` carries the live principal, roles and attributes. All credential refusals return the same 401 problem. A key uses a public `key_` identifier followed by a dot and at least 256 bits of random material. Storage retains its SHA-256 digest, owner, expiry and status. Authentication compares digests in constant time and checks tenant, key, principal and role state for every request.

| Administrative method | Effect |
| --- | --- |
| `set_role(ctx, tenant_ref, name, enabled)` | Create or change a tenant role. Disabling it immediately removes its authority. |
| `create_principal(ctx, principal_ref, name, roles, attributes)` | Create a principal with an application-assigned `pri_` identifier and enabled roles. |
| `assign_roles(ctx, principal_ref, roles)` | Replace memberships by creating a principal revision. Supply the current revision to detect concurrent edits. |
| `issue_key(ctx, principal_ref, expires=...)` | Issue a key for an enabled principal. Supply an aware expiry instant or omit it for a non-expiring key. |
| `rotate_key(ctx, key_ref, expires=...)` | Revoke the previous key and issue its replacement atomically. |
| `revoke_key(ctx, key_ref)` | Permanently revoke the key. The next authentication fails. |
| `set_enabled(ctx, ref, enabled)` | Enable or disable a tenant, principal or key. A revoked key cannot be re-enabled. |

Use `Ref("other_registered", identifier, revision, tenant)` for these resources. A tenant resource carries its own identifier as its tenant. After bootstrap every administrative mutation authorises the current principal through the active bundle. Mutations use `ctx.request_id` for idempotency, scoped to the actor and tenant. Use a fresh identifier for each distinct command and reuse it only to replay the same command. A repeated issuance or rotation returns the original public key identifier. Recover lost secret material by an authorised rotation. The active bundle can delegate individual operations to named roles. A change that would deny the same caller that operation raises a 409 conflict and records the refusal. Pass `acknowledge_lockout=True` to explicitly accept loss of authority. Both bootstrap and administrative change deadlines surface as the 504 problem `urn:eaief:problem:operation-timeout`.

The `Authenticator` protocol permits another implementation to produce the same context. OIDC and JWKS verification belong to WP-15.

## Offline operator recovery

`Identity.bootstrap(ctx, tenant_name, principal_name, role=...)` binds the packaged rules to the supplied role. Its default is `administrator`. The first provisioning stores that choice with the tenant.

An operator with direct access to the migrated database can restore an already bootstrapped tenant. The command re-enables the tenant and recovery role, creates or re-enables the named principal, selects a policy and issues a one-time key. With no revision supplied it selects the packaged policy for the recovery role. Use `--policy-revision` to select a stored content address and `--role` to choose the role it grants. By default it uses the original bootstrap role. The selected policy must permit the recovered principal to install and activate policy before anything commits.

```sh
eaief admin recover --tenant "$TENANT" --principal "$PRINCIPAL" --name "Recovery curator" --request-id "$REQUEST_ID"
```

Set `EAIEF_DATABASE_URL` in the operator environment or pass `--database`. Treat standard output as a credential on the first successful invocation. The JSON contains a public `identifier` and the one-time `key`. Repeating the same request returns only the identifier. Reusing the request ID with different parameters raises a conflict. The key verifier, selected revision, identity changes and chained `admin.recover` audit record commit together. The audit contains public identifiers. The direct-store programmatic entry point is `OfflineRecovery(enforcement).recover(tenant, principal, name, request_id, revision=..., role=...)`. Ordinary API keys cannot invoke this capability.
