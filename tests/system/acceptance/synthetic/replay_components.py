"""Replay business components against synthetic sources and publish scoped assertion evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[4]
TEMP = Path(gettempdir())
INPUTS = ROOT/".runtime/verified"
PYTHON = TEMP/"e3q11a/service/python.exe"
PG = TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
QUERY = TEMP/"e3q11a/dbt/python.exe"
LLAMA = TEMP/"e3q11-llama"
WEIGHTS = TEMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
PANELS = {
    "analytics": ("analytics/product", [PG,QUERY]),
    "relations": ("catalog/relations", [PG]),
    "temporal": ("catalog/independent_epochs", [PG]),
    "adapters": ("sources/ingestion", [PG]),
    "budget": ("workflow/budget_ledger", []),
    "context": ("context/reference_reopen", [PG,LLAMA,WEIGHTS]),
    "handoff": ("agent/control_modes", [PG,LLAMA,WEIGHTS]),
    "scoring": ("observability/product_ledger", []),
}

def save(path, obj):
    with path.open("x",encoding="utf8",newline="\n") as stream:
        json.dump(obj,stream,ensure_ascii=False,indent=2)
        stream.write("\n")

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def time_now():
    return datetime.now(timezone.utc).isoformat()

def collect(name, output):
    script, extra = PANELS[name]
    program = ROOT/"tests"/(script+".py")
    with TemporaryDirectory(prefix="eaief-ac-sim-"+name+"-",ignore_cleanup_errors=True) as scratch:
        data = Path(scratch)/"data"
        args = [PYTHON,"-I","-B","-X","utf8",program,INPUTS,*extra,data]
        started = time_now()
        run = subprocess.run(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        checkfile = next(iter([f for f in (data/"checks.jsonl",data/"checks.json") if f.is_file()]),None)
        checks = []
        if checkfile:
            checks = ([json.loads(s) for s in checkfile.read_bytes().splitlines()] if checkfile.suffix==".jsonl"
                      else json.loads(checkfile.read_bytes()))
        if run.returncode or not checks or any(c.get("passed") is not True for c in checks):
            raise RuntimeError(f"{name} did not produce a complete passing run: {run.stdout.decode('utf8','replace')[-2500:]}")
        # The source fixtures may contain ephemeral credentials. Retain only assertion
        # observations plus the fingerprints of the original files that contained them.
        dest=output/name
        dest.mkdir(parents=True,exist_ok=False)
        save(dest/"observations.json",checks)
        save(dest/"run.json",dict(panel=name,scope="Fresh synthetic component execution",
             command=[str(x) if x!=data else "<new isolated directory>" for x in args],
             started=started,ended=time_now(),script_sha256=digest(program),interpreter_sha256=digest(PYTHON),
             observation_file=checkfile.name,raw_sha256=digest(checkfile),checks=len(checks),
             saved_sha256=digest(dest/"observations.json"),auxiliary={f.name:digest(f) for f in data.glob("*.json*") if f.is_file()}))
        return name,len(checks)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("panels",nargs="*",metavar="PANEL")
    args=parser.parse_args()
    if set(args.panels)-PANELS.keys() or len(set(args.panels))!=len(args.panels):
        parser.error("Panels must be distinct names from "+", ".join(PANELS))
    with ThreadPoolExecutor(max_workers=3) as workers:
        results={n:workers.submit(collect,n,args.output.resolve()) for n in (args.panels or list(PANELS))}
        for name,job in results.items():
            print(name,job.result()[1],flush=True)
