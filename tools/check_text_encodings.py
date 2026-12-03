"""Check the encoding at first-party text I/O boundaries, independently of the host locale."""

import ast
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = tuple(ROOT / name for name in ("tests", "tools", "datasets", "src"))


def argument(call: ast.Call, name: str, position: int | None = None) -> ast.expr | None:
    """Find either the named argument or the corresponding positional argument."""
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    if position is not None and len(call.args) > position:
        return call.args[position]
    return None


def specified(value: ast.expr | None) -> bool:
    return value is not None and not (isinstance(value, ast.Constant) and value.value is None)


def qualified_name(expr: ast.expr, imports: dict[str, str]) -> str:
    if isinstance(expr, ast.Name):
        return imports.get(expr.id, expr.id)
    if isinstance(expr, ast.Attribute):
        return f"{qualified_name(expr.value, imports)}.{expr.attr}"
    return ""


def encoding_errors(source: bytes) -> Iterator[tuple[int, str]]:
    """Cover path-like receivers and subprocess text streams that Ruff cannot infer."""
    tree = ast.parse(source)
    imports = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = f"{node.module}." if isinstance(node, ast.ImportFrom) else ""
            for alias in node.names:
                imports[alias.asname or alias.name] = prefix + alias.name

    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = qualified_name(call.func, imports)
        receiver, _, method = name.rpartition(".")
        if name in {"importlib.resources.read_text", "importlib.resources.open_text"}:
            encoding = argument(call, "encoding")
        elif method in {"read_text", "write_text"}:
            position = 1 if method == "write_text" else 0
            if receiver in {"pathlib.Path", "pathlib.PosixPath", "pathlib.WindowsPath"}:
                position += 1  # Unbound method called with an explicit path.
            encoding = argument(call, "encoding", position)
        elif name in {"open", "builtins.open", "io.open", "os.fdopen", "codecs.open"}:
            mode = argument(call, "mode", 1)
            if isinstance(mode, ast.Constant) and "b" in str(mode.value):
                continue
            if any(isinstance(arg, ast.Starred) for arg in call.args):
                continue  # A forwarding wrapper does not choose the stream's encoding.
            encoding = argument(call, "encoding", 2 if name == "codecs.open" else 3)
        elif name in {"io.TextIOWrapper", "_io.TextIOWrapper"}:
            encoding = argument(call, "encoding", 1)
        elif name in {"gzip.open", "bz2.open", "lzma.open"}:
            mode = argument(call, "mode", 1)
            if not isinstance(mode, ast.Constant) or "t" not in str(mode.value):
                continue  # Compressed streams default to bytes.
            encoding = argument(call, "encoding", None if name == "lzma.open" else 3)
        elif method == "open" and name != "os.open":
            # Untyped paths are common in fixtures. Match path modes, not ZipFile member names.
            mode = argument(call, "mode", 0)
            if mode is not None and not (
                isinstance(mode, ast.Constant)
                and isinstance(mode.value, str)
                and set(mode.value) <= set("rwax+t")
            ):
                continue
            encoding = argument(call, "encoding", 2)
        elif name in {"subprocess.getoutput", "subprocess.getstatusoutput"}:
            encoding = argument(call, "encoding")
        elif name in {
            "subprocess.run",
            "subprocess.Popen",
            "subprocess.check_output",
            "subprocess.call",
            "subprocess.check_call",
        }:
            switches = [argument(call, key) for key in ("text", "universal_newlines", "errors")]
            if not any(
                specified(v) and not (isinstance(v, ast.Constant) and not v.value) for v in switches
            ):
                continue
            encoding = argument(call, "encoding")
        else:
            continue
        if not specified(encoding):
            yield call.lineno, method


def check(paths: Sequence[Path]) -> int:
    """Check standard openers with Ruff and report missed first-party call sites by line."""
    status = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--quiet",
            "--isolated",
            "--preview",
            "--select",
            "PLW1514",
            *paths,
        ],
        check=False,
    ).returncode
    checked = 0
    for path in paths:
        files = sorted(path.rglob("*.py")) if path.is_dir() else [path]
        for file in files:
            checked += 1
            for line, method in encoding_errors(file.read_bytes()):
                print(f"{file}:{line}: {method} needs an explicit text encoding")
                status = 1
    if status == 0:
        print(f"Checked {checked} Python files for explicit text encodings.")
    return status


if __name__ == "__main__":
    sys.exit(check([Path(arg) for arg in sys.argv[1:]] or SOURCES))
