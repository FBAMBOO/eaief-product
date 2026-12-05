# EAIEF

EAIEF is a Python framework for giving AI agents traceable evidence and governing how they use it.
The 3.0 development series includes the kernel, domain models, adapter contracts and a CLI.
Domain services and agent interfaces are scheduled in the [work packages](docs/development/work-packages.md).

## Quick start

From a checkout with Python 3.11 or later, create and activate a virtual environment, then run these commands.

```sh
python -m pip install -e ".[dev]"
eaief --version
eaief config show
eaief contracts export
pytest
```

The foundation supports Linux in this cycle. The 2026-12-05 decision defers Windows and macOS. Start with the
[foundation guide](docs/user/foundation.md) for configuration, secret references, identifiers and plugins.
Use the [domain contracts guide](docs/user/domain-contracts.md) for revision digests, payload validation,
state changes, contract export and adapter conformance kits.
For the source registry, connectors, parser plugins and reproducible example data, see [source inputs](docs/user/source-inputs.md).
See the [architecture](docs/architecture/architecture.md),
[acceptance framework](docs/acceptance/acceptance-framework.md) and
[development manual](docs/development/development-manual.md) for the design and contribution process.
The [research export](legacy/README.md) and [v2 contracts](contracts/v2/README.md) are historical references.

For evidence bindings, two-clock queries and witness access, see the [catalogue guide](docs/user/catalogue.md).

For tenant-scoped schemas, compatibility, governed previews and resumable migrations, see the [type registry guide](docs/user/type-registry.md).
