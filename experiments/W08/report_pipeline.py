"""Compile a restricted EngineeringPlan and execute its signed local report pipeline."""
import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path
import runpy
import sys


PLAN = {"target":"SIM-local", "metric":"productivity.v2", "teams":["A","B"], "parameter":"Team",
        "watermarks":["v1","v2"], "model":"fct_employee_productivity_daily", "export":"EXCELOPENXML",
        "strategy":"approved activation with compare-and-swap and historical rollback"}
RUNTIME = {"dbt-core":"1.12.7", "dbt-duckdb":"1.11.1", "duckdb":"1.4.2"}
EDGES = [("work_fact","fct_employee_productivity_daily"),("time_fact","fct_employee_productivity_daily"),
         ("employee_dim","fct_employee_productivity_daily"),("fct_employee_productivity_daily","TeamRows"),
         ("TeamRows","team.rdl"),("team.rdl","team.xlsx"),("team.xlsx","activation")]


def compile_plan(plan):
    if plan != PLAN:
        raise ValueError("Unsupported parameter, watermark or engineering target")
    return {"inputs":plan, "dependencies":EDGES, "steps":["build local DuckDB snapshots", "dbt build and test",
            "render Team parameter","read back source keys and workbook rows", "approve or roll back local pointer"]}


def execute(plan, inputs, cache, output):
    pipeline = compile_plan(plan)
    if sys.version_info[:3] != (3,14,10) or any(version(k)!=v for k,v in RUNTIME.items()):
        raise RuntimeError("Pipeline requires the pinned reporting process")
    script = inputs/"E3/integration/report_path.py"
    if hashlib.sha256(script.read_bytes()).hexdigest() != "62848be4e2308b344a119295212c9593c7fc6a5b0a201b6aca9702b747cc3149":
        raise ValueError("Changed signed report pipeline")
    output.mkdir(parents=True,exist_ok=False)
    (output/"pipeline.json").write_text(json.dumps(pipeline,indent=2),encoding="utf8")
    args=argparse.Namespace(f1=inputs/"F11",e1=inputs/"E1",e2=inputs/"E2",cache=cache,out=output/"render")
    runpy.run_path(str(script))["main"](args)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("plan","inputs","cache","output"):
        parser.add_argument(field,type=Path)
    args=parser.parse_args()
    execute(json.loads(args.plan.read_bytes()),args.inputs.resolve(),args.cache.resolve(),args.output.resolve())
