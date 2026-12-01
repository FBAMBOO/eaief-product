"""Materialize the versioned W09 overlay in a new temporary tree and start its guarded CASE-05 on request."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]


def base_files():
    files={p for p in (ROOT/"src").rglob("*") if p.is_file() and p.suffix in {".py",".sql",".html"}}
    paths=("tests/execution/broker_fixture.py","tests/agent/receiver_fixture.py","tests/agent/workflow_fixture.py",
           "tests/validation/validation_fixture.py","tests/planning/capability_fixture.py","tests/context/context_fixture.py",
           "tests/catalog/source_fixture.py","tests/registry/fixture.py","tests/knowledge/authority_fixture.py",
           "experiments/W08/semantic_query.py")
    return sorted(files|{ROOT/name for name in paths})


def digest(raw):return sha256(raw).hexdigest()


@contextmanager
def load_product(build):
    """Load once in a fresh isolated interpreter. Every copied baseline and overlay member is pinned."""
    build=Path(build).resolve()
    manifest=json.loads(build.read_bytes())
    artifact=manifest["artifact"]
    if manifest["integration_sources"]["runtime.py"]!=digest(Path(__file__).read_bytes()):
        raise ValueError("Runtime does not belong to this build")
    archive=build.parent/artifact["path"]
    if digest(archive.read_bytes())!=artifact["sha256"]:raise ValueError("Product archive digest differs")
    if any(k=="eaief" or k.startswith(("eaief.","adapters.agent")) for k in sys.modules):
        raise RuntimeError("Load the selected product in a new interpreter before importing any product modules")
    with TemporaryDirectory(prefix="eaief-w09-build-",ignore_cleanup_errors=True) as temp:
        checkout=Path(temp).resolve()
        def store(name,raw):
            path=(checkout/name).resolve()
            if not path.is_relative_to(checkout):raise ValueError("Invalid product member")
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        for name,pin in manifest["support_files"].items():
            path=(ROOT/name).resolve()
            if not path.is_relative_to(ROOT):raise ValueError("Invalid support file")
            data=path.read_bytes()
            if digest(data)!=pin:raise ValueError("Changed supporting component "+name)
            store(name,data)
        with ZipFile(archive) as z:
            if sorted(z.namelist())!=sorted(artifact["members"]):raise ValueError("Product member set differs")
            for name,pin in artifact["members"].items():
                data=z.read(name)
                if digest(data)!=pin:raise ValueError("Product member digest differs: "+name)
                store("src/"+name if name.startswith("eaief/") else name,data)
        sys.path[:0]=[str(checkout),str(checkout/"src")]
        from eaief.execution import ConditionalSource
        if not Path(sys.modules[ConditionalSource.__module__].__file__).resolve().is_relative_to(checkout):
            raise RuntimeError("The normal execution port did not resolve to the new product")
        yield checkout


def formal_case(build,inputs,pg,out):
    # Governing records live in the project archive. The first gate checks the exact build before staging anything.
    sys.path.insert(0,str(ROOT/"tests/system"))
    from permit_guard import start
    start("W12-T09",build=build)
    with load_product(build) as checkout:
        case=runpy.run_path(str(checkout/"tests/system/cases/CASE-05/run_case.py"),run_name="integrated_case05")
        case["run"](inputs,pg,out,build)


if __name__=="__main__":
    if len(sys.argv)!=6 or sys.argv[1]!="case05":
        raise SystemExit("Usage: runtime.py case05 <build manifest> <verified inputs> <pg bin> <new output>")
    formal_case(*(Path(a).resolve() for a in sys.argv[2:]))
