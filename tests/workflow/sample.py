"""Example installed distribution delegating persistence to the local workflow plugin."""

from eaief.kernel.plugins import PluginManifest, discover_plugins


class Workshop:
    """Delegate scheduling extensions and expose the complete public workflow surface."""

    def __init__(self, delegate):
        self.delegate = delegate

    async def start(self, context, task, idempotency_key):
        return await self.delegate.start(context, task, idempotency_key)

    async def signal(self, context, run, signal):
        await self.delegate.signal(context, run, signal)

    async def query(self, context, run):
        return await self.delegate.query(context, run)

    async def cancel(self, context, run, reason):
        return await self.delegate.cancel(context, run, reason)

    async def resume(self, context, run, lease):
        return await self.delegate.resume(context, run, lease)

    async def acquire(self, run, holder):
        return await self.delegate.acquire(run, holder)


class Binding:
    def __init__(self, options):
        self.local = discover_plugins("eaief.workflow")["local"].factory(options)

    def bind(self, *args, **kwargs):
        return Workshop(self.local.bind(*args, **kwargs))


def sample(options):
    return Binding(options)


sample.manifest = PluginManifest(
    name="sample",
    port="WorkflowEngine",
    version="1.0",
    capabilities=("delegate",),
    configuration_schema={"type": "object"},
)
