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

## Run an embedded inspection

From the checkout, run the example against an isolated SQLite store
with an English inspection record and a scripted model. The test
builds the tenant, grants, requirements and budget locally.

```sh
uv run pytest -q --cov-fail-under=0 'tests/integration/test_workflow_recovery.py::test_embedded_analysis_uses_the_gate_and_one_budgeted_call[asyncio-sqlite-supported]'
```

The example below is the code the supported case runs. The host supplies
a configured runtime with an explicit store location, an authenticated
context and the input records. Its `prepare_run` function supplies a
`RunTask` bound to the created task after the limits are configured.
The sample explicitly selects the scripted test double. An installed
application must supply its own model provider.

```python
from dataclasses import replace

from eaief import Engine


async def inspect_record(
    runtime, scripted_provider, ctx, create, prompt, envelope, spec, prepare_run
):
    config = replace(runtime, workflow="local", model=scripted_provider)
    engine = Engine(config)
    try:
        operation = await engine.tasks.create(ctx, create, prompt, envelope, spec)
        task = operation.task
        command = await prepare_run(task)
        result = await engine.tasks.run(ctx, command)
        view = await engine.tasks.read(ctx, task)
        delivery = None
        if view.task.delivery is not None:
            delivery = await engine.tasks.delivered(ctx, task)
        return result, view.task.state, delivery
    finally:
        await engine.close()
```

The supported inspection completes with a released answer. Repeating
the run makes no second model call. A missing delivery can mean that
the task needs input. Check its state and outstanding step before you
resume. See [embedded tasks](docs/user/tasks.md) for configuration,
recovery and operator actions.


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

For reviewed knowledge, its use, its withdrawal, holds and deletion, see the [knowledge guide](docs/user/knowledge.md).

For tenant-scoped schemas, compatibility, governed previews and resumable migrations, see the [type registry guide](docs/user/type-registry.md).
