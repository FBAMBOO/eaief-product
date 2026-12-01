# EAIEF

EAIEF is a Python framework for giving AI agents traceable evidence and governing how they use it.
The 3.0 development series starts with the kernel, plugin discovery and a configuration CLI.
Domain services and agent interfaces are scheduled in the [work packages](docs/development/work-packages.md).

## Quick start

From a checkout with Python 3.11 or later, create and activate a virtual environment, then run these commands.

```sh
python -m pip install -e ".[dev]"
eaief --version
eaief config show
pytest
```

The foundation runs locally on Linux, macOS and Windows. Start with the
[foundation guide](docs/user/foundation.md) for configuration, secret references, identifiers and plugins.
See the [architecture](docs/architecture/architecture.md),
[acceptance framework](docs/acceptance/acceptance-framework.md) and
[development manual](docs/development/development-manual.md) for the design and contribution process.
The [research export](legacy/README.md) and [v2 contracts](contracts/v2/README.md) are historical references.
