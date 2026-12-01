"""Unpack the built SIM candidate into an independent directory and use its public entry points."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import gettempdir
from uuid import uuid4
import shutil
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]


def exercise(bundle, output, validator):
    with ExitStack() as cleanup:
        # initdb checks postgres.exe as a restricted Windows OS account and must traverse its working directory.
        base = Path(gettempdir()).resolve()
        home = base / ("eaief-distribution-" + uuid4().hex)
        home.mkdir(mode=0o755)
        assert home.resolve().parent == base and home.name.startswith("eaief-distribution-")
        cleanup.callback(shutil.rmtree, home)
        product = home / "product"
        product.mkdir()
        with ZipFile(bundle) as z:
            inventory = json.loads(z.read("inventory.json"))
            for key, pin in inventory.items():
                path = (product/key).resolve()
                if not path.is_relative_to(product) or sha256(z.read(key)).hexdigest() != pin:
                    raise ValueError("Invalid distribution member: " + key)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(z.read(key))
        ran = []
        def call(program, *args):
            cmd = [sys.executable, "-I", "-B", "-X", "utf8", program, *map(str,args)]
            p = subprocess.run(cmd, cwd=product, capture_output=True, encoding="utf8", errors="replace", timeout=180)
            if p.returncode:
                raise RuntimeError(program + "\n" + p.stderr[-3200:])
            ran.append({"entry":program,"command":cmd[5:], "stdout_sha256":sha256(p.stdout.encode()).hexdigest()})
            return p.stdout
        originals = [ROOT.parent / name for name in ("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip","EAIEF_F2_E3_zh.zip")]
        call("ops/unpack.py", *originals, ".runtime/verified")
        call("tests/system/distribution_views.py", home/"browser-check", validator)
        ui = json.loads((home/"browser-check/observations.json").read_bytes())
        assert ui["protected_session_removed"] and {r["view"] for r in ui["opened"]}=={f"U{i:02}" for i in range(1,10)}
        cli = "integrations/20261130/analysis-workspace/workspace.py"
        samples=home/"sample"
        call(cli, "example", samples)
        result=json.loads(call(cli,"productivity","--database",samples/"facts.sqlite","--metric-catalog",samples/"metric.json","--cutoff",20))
        answer=json.loads(call(cli,"rules","--corpus",samples/"rules.json","--department","Operations","--term","case-review","--as-of","2026-11-15"))
        advice=json.loads(call(cli,"advice","--variant","D_full","--seed","42"))
        assert advice["final"]["status"]=="cited" and len(advice["final"]["citations"])==3
        draft=json.loads(call("integrations/20261130/analysis-workspace/read_matrix.py","--task","T02","--variant","D_full","--seed","42","--round","matrix"))
        assert draft["business_observation"] and draft["model_draft"]
        transfer=json.loads(call("integrations/20261130/work-orders/transfer.py","--order","W-NATIVE","--from-team","East","--to-team","West"))
        assert result["analysis"]["rates"]==[6,4] and result["analysis"]["causal"] is False
        assert answer["status"]!="unresolved" and transfer["source"]["after_team"]=="West"
        assert transfer["repeat"]==transfer["accepted"] and transfer["source"]["after_revision"]==8
        report=dict(candidate_sha256=sha256(bundle.read_bytes()).hexdigest(), files=len(inventory), checked_inputs={p.name:sha256(p.read_bytes()).hexdigest() for p in originals},
                    extracted_into_new_directory=True, shared_external_dependencies="Configured local interpreters, PostgreSQL binaries, dbt, ReportViewer packages and schema runtime",
                    windows_workspace=ui, productivity=result["analysis"],rules=answer["status"],training_rule=advice["final"],work_order=transfer, entrypoints=ran)
        with output.open("x",encoding="utf-8") as fp:
            json.dump(report,fp,indent=2,ensure_ascii=False)
        print(report["candidate_sha256"],report["files"],report["productivity"],report["rules"])


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("bundle",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("validator",type=Path)
    args=p.parse_args()
    exercise(args.bundle.resolve(),args.output.resolve(),args.validator.resolve())
