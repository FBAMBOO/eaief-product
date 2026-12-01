"""Single-request subprocess bridge to the locked E2 catalog, with no external service access."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

p=argparse.ArgumentParser()
for name in ("e2","model","principal","query"): p.add_argument("--"+name,required=True)
p.add_argument("--candidate",type=Path)
a=p.parse_args()
sys.path.insert(0,str(Path(a.e2).resolve()/"p05"))
if a.candidate:
    sys.path.insert(0,str(a.candidate.resolve().parent))
    import importlib.util
    spec=importlib.util.spec_from_file_location("chosen_candidate",a.candidate.resolve())
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    Engine=module.Engine
else:
    from engine_v3 import Engine
with tempfile.TemporaryDirectory() as td, Engine(1000,td,Path(a.model)) as catalog:
    print(json.dumps(catalog.search(a.principal,a.query)))
