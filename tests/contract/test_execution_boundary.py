"""Only the execution broker owns the Tool effect methods in production code."""

import ast
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from eaief.kernel.errors import ConfigurationError
from eaief.model import Lease
from eaief.ports.storage import Leases, UnitOfWork, require_lease

pytestmark = pytest.mark.contract
SOURCE = Path(__file__).resolve().parents[2] / "src/eaief"
# These are existing asynchronous cancellation operations on other published types.
OTHER_CANCEL = {
    "services/task_runtime.py": {"self.workflow", "scope"},
    "adapters/models/_stream_handle.py": {"self._scope"},
    "adapters/models/completion.py": {"self.scope", "active"},
    "adapters/models/litellm.py": {"group.cancel_scope"},
    "adapters/storage/sqlite/__init__.py": {"physical", "owner"},
    "ports/testing/models.py": {"provider"},
    "ports/testing/workflow.py": {"resumed"},
}


def effect_references(path, source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in ("submit", "cancel", "compensate"):
            if node.attr == "cancel" and ast.unparse(node.value) in OTHER_CANCEL.get(path, ()):
                continue
            yield node.lineno


def test_effect_methods_belong_to_execution():
    forbidden = {}
    for file in SOURCE.rglob("*.py"):
        name = file.relative_to(SOURCE).as_posix()
        if name.startswith("services/execution/"):
            continue
        lines = list(effect_references(name, file.read_text(encoding="utf-8")))
        if lines:
            forbidden[name] = lines
    assert not forbidden, forbidden


@pytest.mark.parametrize("attribute", ["submit", "cancel", "compensate"])
def test_effect_reference_and_alias_are_detected(attribute):
    assert list(
        effect_references("services/planning/service.py", f"effect = adapter.{attribute}\neffect()")
    ) == [1]
    if attribute == "cancel":
        for receiver in ("self.workflow", "scope"):
            assert not list(effect_references("services/task_runtime.py", f"{receiver}.cancel()"))
        assert list(effect_references("services/other.py", "scope.cancel()")) == [1]
        assert list(effect_references("services/other.py", "self.workflow.cancel()")) == [1]
        assert list(effect_references("services/task_runtime.py", "adapter.cancel()")) == [1]
        assert list(effect_references("ports/testing/other.py", "resumed.cancel()")) == [1]
        assert list(effect_references("ports/testing/workflow.py", "adapter.cancel()")) == [1]


@pytest.mark.anyio
async def test_ordinary_lease_store_refuses_operations_that_require_a_fence():
    unit = create_autospec(UnitOfWork, instance=True, spec_set=True)
    unit.leases.return_value = create_autospec(Leases, instance=True, spec_set=True)
    lease = create_autospec(Lease, instance=True)
    with pytest.raises(ConfigurationError, match="requires fenced leases"):
        await require_lease(unit, lease)
    unit.leases.return_value.acquire.assert_not_called()
    unit.leases.return_value.release.assert_not_called()
