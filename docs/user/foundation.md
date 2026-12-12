# Using the EAIEF foundation

Install EAIEF from the checkout with Python 3.11 or later. `eaief --version` reads the installed
distribution metadata. `eaief config show` prints the effective configuration as JSON. A configuration
error exits with status 1 and writes a problem document to standard error.

## Configuration and secrets

`eaief.kernel.config.Settings` reads defaults, then `eaief.toml` in the working directory, then
`EAIEF_*` environment variables, then explicit constructor keyword arguments. Later sources take
precedence. Mappings merge by key. Field names in TOML and Python are lowercase. Environment keys
use the prefix and the field name, for example `EAIEF_LOG_LEVEL`. The `secrets` environment value is a
JSON object. Only the built-in sources described here participate.

| Setting | Default | Accepted values |
|---|---|---|
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `control_mode` | `hybrid` | `agent_autonomous`, `hybrid`, `eaief_controlled` |
| `secrets` | Empty mapping | Logical names mapped to `secret://provider/name` references |

```toml
log_level = "WARNING"
[secrets]
catalog = "secret://env/CATALOG_TOKEN"
```

With this file present, `Settings(log_level="DEBUG")` selects `DEBUG`. The CLI and settings dumps
mask each secret reference. Parsing a reference does not read the secret. Direct adapters and plugin
adapters implement the asynchronous `eaief.ports.SecretProvider.resolve(name)` protocol.

```python
from eaief.adapters.secrets import EnvironmentSecretProvider
from eaief.kernel.config import Settings
from eaief.kernel.secrets import SecretReference, resolve_secret


async def catalog_credential():
    settings = Settings()
    location = SecretReference.parse(settings.secrets["catalog"].get_secret_value())
    return await resolve_secret(location, {"env": EnvironmentSecretProvider()})
```

This returns a masked `pydantic.SecretStr`. Reveal its value only at the external call that needs it.
Provider names begin with a lowercase ASCII letter and may contain digits and hyphens. A secret name
is one component made of ASCII letters, digits, underscores, dots or hyphens, starting with a letter,
digit or underscore and ending with a character other than a dot. Supply an operator-controlled
directory to `FileSecretProvider(directory)`; lookup verifies the resolved regular file is inside
that directory and preserves its UTF-8 contents, including any trailing newline. Unknown providers,
missing or empty values, inaccessible files and invalid UTF-8 produce `SecretUnavailable`.

## Identifiers, references and time

`eaief.kernel.clock.SystemClock.now()` returns an aware UTC `datetime`.
`ControllableClock(instant)` normalises an aware instant to UTC and supports `set` and `advance`
with microsecond precision. Inject a clock when creating an `IdGenerator`.

```python
from eaief.kernel.clock import SystemClock
from eaief.kernel.ids import IdGenerator, parse_id
from eaief.kernel.refs import Ref

ids = IdGenerator(SystemClock())
task = Ref(kind="task", id=ids.new("tsk"), tenant="example", revision=1)
uuid = parse_id(task.id, expected_prefix="tsk")
```

Prefixes start with a lowercase ASCII letter and may include lowercase letters and digits. The
generator adds the underscore. UUIDv7 encodes Unix milliseconds. Within one prefix, a shared generator orders IDs
within the same millisecond and across clock rollback, including concurrent callers. Ordering
across generators is by timestamp, with no coordinated order within one millisecond.
`parse_id` rejects noncanonical spelling, an incorrect prefix, version or RFC variant.
`Ref` is an immutable tenant, v2 kind, prefixed ID and positive integer revision. Task, source
and context references check the published `tsk`, `src` and `ctx` prefixes.

## Requests, canonical data and errors

`eaief.kernel.context.RequestContext` takes `tenant`, `principal`, `roles`, `attributes`, `purpose`,
`request_id`, `trace_id` and `control_mode`. Construct it per request. Roles are frozen and nested
JSON policy attributes are copied into read-only mappings and tuples.

`eaief.kernel.canonical.canonical_json(value)` returns RFC 8785 UTF-8 bytes. `digest(value)`
hashes those bytes with SHA-256 and returns `sha256:<lowercase hex>`. Inputs must fit the
canonical JSON domain, including finite floats and integers within the safe IEEE 754 range.

Catch `eaief.kernel.errors.EAIEFError` at a service boundary. Its `problem_details(instance=...)`
method returns RFC 9457 fields. Supply a public message and an optional occurrence URI.

| Exception | Problem code | HTTP status |
|---|---|---|
| `EAIEFError` | `internal-error` | 500 |
| `InvalidValue` | `invalid-value` | 422 |
| `ConfigurationError` | `invalid-configuration` | 400 |
| `SecretUnavailable` | `secret-unavailable` | 503 |
| `InvalidPlugin` | `invalid-plugin` | 422 |
| `OperationTimeout` | `operation-timeout` | 504 |
| `CommitOutcomeUnknown` | `commit-outcome-unknown` | 504 |

The administrative deadline expiring before final commit returns “The administrative deadline expired.” Expiry once final commit starts returns “The outcome is unknown. Repeat the same request.” Retain the request ID and original arguments, including any key registration, for that repeat.

Each type URI starts with `urn:eaief:problem:` and ends with the problem code.

## Plugin authors

Register a callable through your distribution's entry points. This declaration registers a source plugin.

```toml
[project.entry-points."eaief.sources"]
sample = "sample_source:make"
```

The callable accepts a configuration mapping and returns an adapter. Assign its manifest before
discovery.

```python
def make(config):
    return SampleSource(config)


make.manifest = {
    "name": "sample",
    "version": "1.0",
    "port": "SourceConnector",
    "capabilities": ["read"],
    "configuration_schema": {"type": "object", "additionalProperties": False},
}
```

`eaief.kernel.plugins.discover_plugins(group)` loads descriptors from installed distributions,
validates the entire group and returns a name-to-`Plugin` mapping. Each registration exposes
`manifest` and `factory`. Importing a descriptor executes third-party Python, so install trusted
plugins. Discovery does not instantiate adapters. Names must match their entry points, versions
follow PEP 440, capabilities are unique nonempty strings and configuration schemas use
JSON Schema Draft 2020-12, including boolean schemas. Invalid manifests, unknown groups or duplicate names raise `InvalidPlugin`.

| Entry-point group | Manifest port |
|---|---|
| `eaief.sources` | `SourceConnector` |
| `eaief.models` | `ModelProvider` |
| `eaief.embedders` | `Embedder` |
| `eaief.policy` | `PolicyEngine` |
| `eaief.tools` | `Tool` |
| `eaief.workflow` | `WorkflowEngine` |
| `eaief.verifiers` | `ClaimVerifier` |
| `eaief.parsers` | `Parser` |
| `eaief.secrets` | `SecretProvider` |
| `eaief.telemetry` | `Telemetry` |

The port conformance kits start in WP-02. WP-01 verifies registration and the built-in secret adapters.
The integration extras in the [architecture](../architecture/architecture.md) reserve their names
until their work packages add the corresponding adapters.

### Governed Tool dispatch

A trusted application constructs the Tool from the installed manifest and configuration and registers that instance under the exact adapter revision in `CapabilityRegistry(configured=...)`. The unbound instance supplies a local, side-effect-free `describe`. Registration and submission both check the binding convention. `BindableTool.bind(grant, /)` returns a fresh instance for one call. Keep the published signatures of `submit`, `status`, `readback`, `cancel` and `compensate`.

Each method passes its actual arguments to `eaief.ports.tool_dispatch.handoff` and supplies one transport callback. Only that callback receives the action digest, intent, execution, stable idempotency key, store-issued fence, deadline and read-only credentials for the operation. An adapter sends the key and fence, disables transport retries, honors the deadline and returns an untrusted report or a candidate receipt. Keep credentials within the call. Only the broker records approvals, journal entries, attempts and receipts. A local plugin runs as trusted application code. The grant protects against request data and adapter mistakes. Python cannot isolate hostile code installed in the same process.

The broker installs its own gate in the current task during the invocation. The gate compares object identity and actual method arguments, rereads the committed journal point and live store fence, and permits one exchange while the target claim is held. Separate broker instances cannot redeem one another's grants. A fixed-detail dispatch error distinguishes missing authority, a stale fence, an elapsed deadline, unsupported operations, uncertain outcomes and unavailable observations. When the target explicitly refuses an operation, the configured adapter must identify valid evidence of definitive refusal. Avoid transport error text in public exceptions.

The standalone workshop example under `tests/fixtures/workshop_tool/` exercises the published signatures with an injected instrument. Plugin authors can run the authority and credential checks in `eaief.ports.testing.tools` using an independent target call counter.
