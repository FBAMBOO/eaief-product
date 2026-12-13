import ast
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

SOURCE = Path(__file__).resolve().parents[2] / "src" / "eaief"
EDGES = {
    "": {"engine"},
    "kernel": set(),
    "model": {"kernel"},
    "ports": {"model", "kernel"},
    "services": {"ports", "model", "kernel"},
    "adapters": {"ports", "model", "kernel"},
    "engine": {"services"},
    **dict.fromkeys(
        ("api", "mcp", "gateway", "sdk", "console", "eval", "cli"), frozenset({"engine"})
    ),
}


def imported_modules(tree, package):
    """Yield the potential module for each import, including from-lists and literal dynamic imports."""
    nodes = list(ast.walk(tree))
    dynamic_functions = {"__import__"}
    importlib_names = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
                if alias.name == "importlib":
                    importlib_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            try:
                target = resolve_name(name, package)
            except ImportError:
                yield node.lineno, "<unresolved>"
                continue
            for alias in node.names:
                yield node.lineno, target + "." + alias.name
                if target == "importlib" and alias.name == "import_module":
                    dynamic_functions.add(alias.asname or alias.name)
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        dynamic = isinstance(func, ast.Name) and func.id in dynamic_functions
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            dynamic |= func.value.id in importlib_names and func.attr == "import_module"
        if dynamic:
            arg = node.args[0] if node.args else None
            target = (
                arg.value
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                else "<unresolved>"
            )
            try:
                location = package
                if target.startswith(".") and len(node.args) > 1:
                    anchor = node.args[1]
                    if isinstance(anchor, ast.Constant) and isinstance(anchor.value, str):
                        location = anchor.value
                    elif not (isinstance(anchor, ast.Name) and anchor.id == "__package__"):
                        target = "<unresolved>"
                target = resolve_name(target, location)
            except ImportError:
                target = "<unresolved>"
            yield node.lineno, target


def workflow_tool_import(path, module):
    """Workflow code may use the execution broker. It must not import Tool bindings."""
    if path.parts[:2] != ("adapters", "workflow") and path.as_posix() not in {
        "__init__.py",
        "engine/runtime.py",
        "services/task_actions.py",
        "services/task_runtime.py",
        "services/requirements/enrichment.py",
        "services/task_clarification.py",
        "services/task_review.py",
        "services/task_intake.py",
        "engine/stages.py",
        "services/workflow.py",
        "ports/workflow.py",
        "ports/workflow_storage.py",
        "ports/testing/workflow.py",
    }:
        return False

    # A whole module or star import could also expose the Tool re-export.
    if module.removesuffix(".*") in {
        "eaief.adapters",
        "eaief.ports",
        "eaief.ports.adapters",
        "eaief.ports.testing",
    }:
        return True
    return any(
        module == target or module.startswith(target + ".")
        for target in (
            "eaief.adapters.tools",
            "eaief.ports.Tool",
            "eaief.ports.adapters.Tool",
            "eaief.ports.tool_dispatch",
            "eaief.ports.testing.Tool",
            "eaief.ports.testing.tool_kit",
            "eaief.ports.testing.tools",
        )
    )


def forbidden(path, source):
    """Return file, line and target for every disallowed edge from one product module."""
    layer = path.parts[0] if len(path.parts) > 1 else ""
    package = ".".join(("eaief", *path.parts[:-1]))
    errors = []
    for line, module in imported_modules(ast.parse(source, filename=str(path)), package):
        root, _, target = module.partition(".")
        destination = target.split(".")[0]
        prohibited = root in {"legacy", "tests", "datasets", "src", "<unresolved>"}
        if root in {"hypothesis", "pytest"}:
            prohibited = True
        if layer in {"model", "ports"} and root not in sys.stdlib_module_names and root != "eaief":
            libraries = (
                {"pydantic", "pydantic_core", "jsonschema", "referencing"}
                if layer == "model"
                else set()
            )
            prohibited |= root not in libraries
        if root == "eaief":
            prohibited = not destination or destination not in ({layer} | EDGES.get(layer, set()))
            prohibited |= workflow_tool_import(path, module)
        if prohibited:
            errors.append(f"{path.as_posix()}:{line} imports {module}")
    return errors


def test_product_imports_follow_architecture():
    layers = {p.name for p in SOURCE.iterdir() if (p / "__init__.py").is_file()}
    assert layers == EDGES.keys() - {""}
    problems = [
        error
        for path in SOURCE.rglob("*.py")
        for error in forbidden(path.relative_to(SOURCE), path.read_text(encoding="utf-8"))
    ]
    assert problems == []


@pytest.mark.parametrize(
    ("path", "bad", "valid"),
    [
        (
            "adapters/workflow/local.py",
            "from ..tools.base import BoundTool as Adapter",
            "from ...ports.adapters import WorkflowEngine",
        ),
        (
            "adapters/workflow/steps/run.py",
            "import importlib as il\nil.import_module('eaief.adapters.tools.http')",
            "from ...workflow import Local",
        ),
        (
            "__init__.py",
            "from eaief.ports import Tool",
            "from .engine.runtime import Engine",
        ),
        (
            "engine/runtime.py",
            "from eaief.ports import Tool",
            "from eaief.services.task_runtime import Tasks",
        ),
        (
            "services/task_runtime.py",
            "from eaief.ports import Tool",
            "from eaief.ports.workflow import Invocation",
        ),
        (
            "services/requirements/enrichment.py",
            "from eaief.ports import Tool",
            "from eaief.ports.workflow_storage import workflow_data",
        ),
        (
            "services/task_clarification.py",
            "from eaief.ports import Tool",
            "from eaief.services.requirements import Requirements",
        ),
        (
            "services/task_review.py",
            "from eaief.ports import Tool",
            "from eaief.ports.delivery_storage import delivery_data",
        ),
        (
            "services/task_intake.py",
            "from eaief.ports import Tool",
            "from eaief.ports import SecurityUnit",
        ),
        (
            "engine/stages.py",
            "from eaief.ports import Tool",
            "from eaief.services import workflow",
        ),
        (
            "services/workflow.py",
            "from eaief.ports import Tool",
            "from eaief.services.execution import ExecutionBroker",
        ),
        (
            "services/task_actions.py",
            "from eaief.ports.adapters import Tool",
            "from eaief.services.execution import ExecutionBroker",
        ),
        ("ports/workflow.py", "from .adapters import Tool", "from .storage import SecurityUnit"),
        (
            "ports/workflow_storage.py",
            "from .tool_dispatch import BindableTool",
            "from .storage import UnitOfWork",
        ),
        (
            "ports/testing/workflow.py",
            "from eaief.ports import adapters as api",
            "from eaief.ports.testing import workflow_engine_kit",
        ),
        (
            "ports/testing/workflow.py",
            "from eaief.ports import *",
            "from eaief.ports import WorkflowEngine",
        ),
        ("kernel/clock.py", "import eaief.services", "from .errors import InvalidValue"),
        ("kernel/clock.py", "from .. import services", "from datetime import datetime"),
        ("engine/run.py", "from eaief.adapters import storage", "from eaief.services import admin"),
        (
            "services/sources/read.py",
            "from ...adapters import sources",
            "from ...ports import SecretProvider",
        ),
        ("cli/main.py", "from eaief.kernel import config", "from eaief import engine"),
        ("model/state.py", "from legacy import data", "from eaief import kernel"),
        ("model/types.py", "import click", "from pydantic import BaseModel"),
        ("ports/api.py", "import pydantic", "from eaief.model import Claim"),
        ("model/info.py", "from eaief.ports import Store", "from eaief.kernel import refs"),
        ("ports/testing/__init__.py", "import hypothesis", "from typing import Protocol"),
        ("ports/testing/__init__.py", "import pytest", "from eaief.ports import Tool"),
        (
            "ports/tools.py",
            "from eaief.services import execution",
            "from eaief.model import Execution",
        ),
        (
            "adapters/storage/__init__.py",
            "from tests.unit import data",
            "from ...model import state",
        ),
        ("ports/__init__.py", "import datasets.generator", "from ..model import state"),
        (
            "kernel/__init__.py",
            "from importlib import import_module as load\nload('eaief.adapters')",
            "import json",
        ),
        (
            "kernel/__init__.py",
            "import importlib as il\nil.import_module('..model', __package__)",
            "from . import clock",
        ),
        ("kernel/__init__.py", "__import__(module_name)", "import importlib.metadata"),
        (
            "kernel/ids.py",
            "import importlib as il\nil.import_module('.storage', 'eaief.adapters')",
            "from . import clock",
        ),
    ],
)
def test_checker_rejects_deliberate_wrong_import_and_accepts_control(path, bad, valid):
    errors = forbidden(Path(path), bad)
    assert len(errors) == 1 and errors[0].startswith(path + ":")
    assert forbidden(Path(path), valid) == []
