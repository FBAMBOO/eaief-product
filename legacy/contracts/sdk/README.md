# Local v2 client

`ContractClient` loads 95 operations from the F1.1 OpenAPI document and permission manifest. Supply one delegated loopback service port, an authorization function for the current principal and a reference resolver that reauthorizes that same principal. The client checks authorization on send, on readback and before returning each page. The P01 contract defines 36 commands and operation status reads. The other 58 reads use individually authorized synthetic records.

```python
from client import ContractClient

def create_and_read(contracts, service_port, session_authority, type_registry, command, request_key):
    api = ContractClient(contracts, service_port,
                         authorize=session_authority, resolve_ref=type_registry.resolve)
    status, operation = api.invoke("create_task", command=command, idempotency_key=request_key)
    if status != 202:
        return status, operation
    return api.invoke("get_operations", resource_id=operation["operation_id"])
```

`session_authority(operation, resource_id)` reads the active session from the authorization source and returns `tenant`, `principal`, `role`, `token`, `permission`, `environment="SIM"` and an integer Unix expiry (`expires`). Returning `None` denies access. Queries accept the contracted `query` parameters. Commands that require a target version take a quoted ETag in `if_match`. SSE replay returns events after validating their order.

The client implements `2.0.0-rc.2`. The legacy entry point handles v1 reads and reauthorization of historical objects. `tests/api/full_contract.py` checks rejection of legacy writes and produces a per-operation matrix of permissions, error states and compatibility.
