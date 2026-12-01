# Isolated deployment management interface

`manager.Deployments(database, tenant, snapshot_key, fixture_port=None)` is the bounded M16 Python API. It uses AES-GCM from `cryptography`. `profiles.json` defines four logical templates. Call `initialize(database)` to create the schema. A trusted provisioner initializes the allowed tenant and profile in `live`, and registers token digests, tenants, profiles, roles, principals, expirations and status in `authority`. The snapshot key remains in memory. Restrict database access to the deployment administrator.

Use `with Deployments(...) as controller` to reuse one connection for a local service lifecycle. Each request checks current authority, commits its transaction and records an audit event. Exiting the context closes the connection. Stop the service before replacing the database and verify the new file before reopening it.

Use distinct principals for the required stages of `command(...)`. Bind the request to the profile, previous revision and request key. Confirm each resulting transition before advancing the deployment.

`backup` returns a reference to the encrypted configuration snapshot. `restore_isolated` replays subsequent authorized configuration changes into a separate copy. Verify the restored state before promotion. Site data, cloud deployments and regional disaster recovery require their own exercises.

An authorized auditor can read the current version and digest through `health`. `fixture_send` targets the loopback receiver configured at initialization on `/fixture`. The controller records intent before sending and prevents retry with the same key after an unknown outcome or interruption. Reconcile the request and receiver ledger by `request_key`. Network zones, model egress, residency and service roles are logical profile settings.
