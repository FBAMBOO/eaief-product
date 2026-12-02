from pathlib import Path

import pytest

from eaief.kernel.clock import SystemClock
from tests.storage.examples import Examples, context

pytestmark = pytest.mark.contract


@pytest.mark.anyio
async def test_documented_storage_example_uses_caller_supplied_path_and_tenant(tmp_path):
    guide = (Path(__file__).resolve().parents[2] / "docs/user/persistence.md").read_text(
        encoding="utf-8"
    )
    example = guide.split("```python\n", 1)[1].split("\n```", 1)[0]
    namespace = {}
    exec(compile(example, "docs/user/persistence.md", "exec"), namespace)
    clock, caller = SystemClock(), context("Another English Workshop")
    prompt = Examples(clock, caller).prompt()
    assert (
        await namespace["persist_prompt"](tmp_path / "chosen file", clock, caller, prompt) == prompt
    )
