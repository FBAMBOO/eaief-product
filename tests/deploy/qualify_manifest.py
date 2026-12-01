"""Bind a completed qualification collection to the eligible product card."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[2]
out=Path(sys.argv[1]).resolve()
inp=root/".runtime/verified"
dispatch=root/"evidence/admission/project-development/dispatch"
read=lambda p:json.loads(p.read_bytes())
pin=lambda p:sha256(p.read_bytes()).hexdigest()
current=read(dispatch/"current.json")
key="W13-T02"
if key not in read(dispatch/current["dispatch"]["path"])["ready_product_cards"]:
    raise ValueError("Card is not ready for local submission")
nodes=read(dispatch/current["registry"]["path"])["records"]
card=next(n for n in read(inp/"plan/dispatch/dag.json")["nodes"] if n["id"]==key)
results=read(out/"assertions.json")
if not results or not all(row["passed"] for row in results):
    raise ValueError("Unverified qualification findings")
sources=["ops/qualification/benchmark.py","ops/qualification/README.md","tests/deploy/qualify_manifest.py","experiments/W13/graph_capacity.py",
         "tests/deploy/lifecycle.py","ops/deploy/manager.py","ops/deploy/profiles.json","ops/deploy/schema.sql"]
drivers=["E1/labs/operations/"+name+".py" for name in ("capacity","pg_restore","recovery")]
manifest=dict(node_id=key,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),
              inputs={n:pin(inp/n) for n in [*card["detail"]["inputs"],*drivers,"E1/labs/service/code/pg_local.py"]},
              upstream_subjects={k:nodes[k]["subject_sha256"] for k in card["deps"]},components={n:pin(root/n) for n in sources},
              evidence={p.relative_to(out).as_posix():pin(p) for p in sorted(out.rglob("*")) if p.is_file()},
              assertions=len(results),passed=len(results),scope=read(out/"report.json")["scope"],limits=read(out/"report.json")["limits"],
              replay="ops/qualification/benchmark.py collect --verified .runtime/verified --pg <pg16.16-bin> --out <fresh-dir>")
path=out/"manifest.json"
with path.open("xb") as target:
    target.write(json.dumps(manifest,indent=2,ensure_ascii=False).encode()+b"\n")
print(key,pin(path))
