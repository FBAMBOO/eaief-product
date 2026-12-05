"""Constructed Messages exchanges and test-owned settings for the installed provider."""

import json
from functools import cache
from pathlib import Path

from eaief.adapters.providers import ProviderBinding
from eaief.kernel.plugins import discover_plugins

EXCHANGES = Path(__file__).with_name("exchanges")
MESSAGE = json.loads((EXCHANGES / "anthropic-message.json").read_bytes())
STREAM = json.loads((EXCHANGES / "anthropic-stream.json").read_bytes())
OPTIONS = {
    "protocol_version": MESSAGE["api_version"].split()[-1],
    "max_tokens": MESSAGE["request"]["max_tokens"],
}
EVENTS = STREAM["response"].encode().split(b"\n\n")
FIRST = b"\n\n".join(EVENTS[:3]) + b"\n\n"
REST = STREAM["response"].encode()[len(FIRST) :]


@cache
def _installed_factory(name):
    """Wire cases reuse the installed factory and bind a fresh adapter for each peer."""
    return discover_plugins("eaief.models")[name].factory


def provider(world, destination, url, keys, name="anthropic", converter=None):
    from tests.contract.test_model_observation_recovery import MODEL
    from tests.contract.test_model_observation_recovery import provider as reference

    source = reference(world, destination, url, keys)
    config = {"model": MODEL, **(OPTIONS if name == "anthropic" else {})}
    return _installed_factory(name)(config)(
        ProviderBinding(source.transport, source.clock, source.prices, litellm_converter=converter)
    )
