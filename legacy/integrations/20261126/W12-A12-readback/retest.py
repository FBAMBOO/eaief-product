"""Run the registered AC-12 business cases and an independent offline comparison on the same inputs."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import runpy
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
NODE="W12-A12"
BUILD=HERE.parent/"W12-T09/build-003/manifest.json"
PROTOCOL=HERE/"retest-protocol.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def store(path,item):
    with path.open("x",encoding="utf8",newline="\n") as f:
        f.write(json.dumps(item,ensure_ascii=False,indent=2)+"\n")


def run(inputs,pg,output):
    sys.path.insert(0,str(ROOT/"tests/system"))
    from permit_guard import start,finish
    binding=start(NODE,build=BUILD)
    pin=binding["integration_build"]["retest_protocol"]["protocol"]
    if (pin["sha256"]!=digest(PROTOCOL) or (ROOT/pin["path"]).resolve()!=PROTOCOL or
            inputs!=ROOT/".runtime/verified"):
        raise ValueError("This exact readback protocol requires its own registered AC-12 decision")
    protocol=read(PROTOCOL)
    if protocol["manifest_sha256"]!=digest(BUILD) or protocol["driver_sha256"]!=digest(Path(__file__)):
        raise ValueError("The reviewed build or runner differs")
    for name,expected in (protocol["support"]|protocol["frozen_inputs"]).items():
        file=(ROOT/name).resolve()
        if not file.is_relative_to(ROOT) or digest(file)!=expected:raise ValueError("Changed protocol input "+name)
    card,=(n for n in read(inputs/"plan/tasks/session_cards.json")["tasks"] if n["id"]==NODE)
    output.mkdir(exist_ok=False,parents=True)
    store(output/"expected.json",dict(binding=binding,oracle=card["system_cases"],acceptance=card["acceptance_baseline"]))
    case=runpy.run_path(str(ROOT/protocol["case_driver"]["path"]),run_name="allowed_order_cases")
    case["run_scenarios"](inputs,pg,output/"scenario",binding)
    analyze=runpy.run_path(str(HERE/"contract_readback.py"),run_name="read_only_contract_comparison")
    store(output/"readback.json",analyze["examine"](output/"scenario"))
    store(output/"finish.json",finish(NODE,binding))
    store(output/"manifest.json",dict(node_id=NODE,product_node="W12-T09",producer_id="EAIEF AC-12 readback runner",
          collected_at=datetime.now(timezone.utc).isoformat(),built_sha256=digest(BUILD),protocol_sha256=digest(PROTOCOL),
          original_cases=[s["id"] for s in card["system_cases"]],scope=protocol["limits"],
          raw={p.relative_to(output).as_posix():digest(p) for p in sorted(output.rglob("*")) if p.is_file()}))


if __name__=="__main__":
    run(*(Path(s).resolve() for s in sys.argv[1:]))
