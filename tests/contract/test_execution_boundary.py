"""Only the execution broker owns the Tool effect methods in production code."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
SOURCE = Path(__file__).resolve().parents[2] / "src/eaief"
# These are existing asynchronous cancellation operations on other published types.
OTHER_CANCEL = {
    "adapters/models/_stream_handle.py": {"self._scope"},
    "adapters/models/completion.py": {"self.scope", "active"},
    "adapters/models/litellm.py": {"group.cancel_scope"},
    "adapters/storage/sqlite/__init__.py": {"physical", "owner"},
    "ports/testing/models.py": {"provider"},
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
