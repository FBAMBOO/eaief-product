"""Exercise core metadata discovery and cold optional conversion in their respective installs."""

import json
import os
import signal
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from eaief.adapters.models.litellm import converter_environment
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from tests.contract.test_model_observation_recovery import EXCHANGE
from tests.contract.test_model_observation_recovery import request as model_request
from tests.providers import messages
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A6"),
    pytest.mark.case("optional-provider-boundary"),
]


@pytest.mark.anyio
async def test_litellm_core_discovery_and_missing_feature(world, monkeypatch):
    # Discovery reads installed metadata without touching or importing the optional distribution.
    if os.environ.get("EAIEF_TEST_REQUIRE_CORE_ONLY") == "1":
        assert find_spec("litellm") is None
    assert "litellm" not in sys.modules
    assert "litellm" in discover_plugins("eaief.models")
    monkeypatch.setattr("eaief.adapters.models.litellm.find_spec", lambda name: None)
    dest = world.target(prefix="dst")
    model = messages.provider(world, dest, "http://127.0.0.1:1/fixture", Keys(), "litellm")
    manifest = await model.capabilities(world.ctx)
    assert manifest.capabilities == () and manifest.limitations
    with pytest.raises(ConfigurationError, match="extra"):
        await model.complete(world.ctx, model_request())
    assert "litellm" not in sys.modules


def test_litellm_environment_excludes_credentials_and_endpoints(monkeypatch):
    monkeypatch.setenv("OUTSIDE_PROVIDER_TOKEN", "workshop")
    monkeypatch.setenv("HTTPS_PROXY", "workshop")
    env = converter_environment()
    assert "HTTPS_PROXY" not in env and "OUTSIDE_PROVIDER_TOKEN" not in env
    assert env["LITELLM_OFFLINE_MODE"] == "true"
    if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":
        assert find_spec("litellm") is not None, "The required optional distribution is absent."


if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":

    def test_litellm_cold_import_and_first_use_under_native_guard(tmp_path):
        assert sys.platform.startswith("linux") and find_spec("litellm") is not None
        probe = Path(__file__).with_name("probes") / "litellm_offline.py"
        env = converter_environment() | {"TMPDIR": str(tmp_path)}

        def run(mode):
            return subprocess.run(
                [sys.executable, "-I", str(probe), mode],
                input=json.dumps(EXCHANGE["response"]).encode(),
                env=env,
                cwd=tmp_path,
                capture_output=True,
                timeout=35,
                check=False,
            )

        assert run("control").returncode == -signal.SIGSYS
        ok = run("conversion")
        assert ok.returncode == 0 and json.loads(ok.stdout) == EXCHANGE["response"]


def test_litellm_conversion_retains_only_strictly_matching_fields():
    from eaief.adapters.models._litellm_local import _projection

    source = {"choices": [{"text": "Four cases."}], "count": 3}
    good = {"choices": [{"text": "Four cases.", "sdk_field": True}], "count": 3, "time": 1}
    for invalid in (good | {"count": "3"}, good | {"choices": []}, {"count": 3}):
        with pytest.raises((ValueError, KeyError)):
            _projection(source, invalid)
    assert _projection(source, good) == source
