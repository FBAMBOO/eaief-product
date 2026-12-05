import pytest
from jsonschema import Draft202012Validator

from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from eaief.ports.testing import embedder_kit
from tests.storage.examples import context

pytestmark = pytest.mark.contract


@pytest.mark.anyio
async def test_discovered_deterministic_embedder_has_the_reference_vectors_and_port():
    registration = discover_plugins("eaief.embedders")["deterministic"]
    config = {"name": "Workshop reference space", "dimension": 16}
    Draft202012Validator(registration.manifest.configuration_schema).validate(config)
    adapter = registration.factory(config)
    assert type(adapter) is DeterministicEmbedder
    ctx = context()
    texts = ("Bronze files were archived.", "The blue crate was weighed.")
    original = DeterministicEmbedder(config["name"], config["dimension"])
    assert await adapter.describe(ctx) == await original.describe(ctx)
    assert await adapter.embed(ctx, texts) == await original.embed(ctx, texts)
    await embedder_kit.check_behaviour(adapter, ctx, texts)


@pytest.mark.parametrize(
    "config",
    [
        {"dimension": 16},
        {"name": "   ", "dimension": 16},
        {"name": "Workroom", "dimension": True},
        {"name": "Workroom", "dimension": 16001},
        {"name": "Workroom", "dimension": 3, "private": "Unpublished option value"},
    ],
)
def test_discovered_embedder_and_its_schema_refuse_invalid_settings(config):
    registration = discover_plugins("eaief.embedders")["deterministic"]
    assert not Draft202012Validator(registration.manifest.configuration_schema).is_valid(config)
    with pytest.raises(ConfigurationError) as refused:
        registration.factory(config)
    assert refused.value.__context__ is None and "Unpublished" not in repr(refused.value)
