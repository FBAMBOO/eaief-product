"""Observe source withdrawal and verified propagation on the three ordinary relation profiles."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from tempfile import gettempdir
from time import monotonic_ns
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from assess_reference_admission import OUT, REV, read, ref, write, content


def run(round_number):
    folder = OUT/"p03-006"
    protocol = read(folder/"protocol.json")
    state = json.loads(content(read(REV/"dispatch/current.json")["ledger"]))["nodes"]["CHECK-P03"]
    assert state["state"]=="READY"
    with ZipFile(ROOT/protocol["candidate"]["path"]) as z:
        inventory = json.loads(z.read("inventory.json"))
        for name,pin in protocol["product_components"].items():
            assert inventory[name] == pin == sha256((ROOT/name).read_bytes()).hexdigest()
    driver = ROOT/protocol["driver"]["path"]
    content(protocol["driver"])
    source_line, = [i for i,s in enumerate(driver.read_text(encoding="utf8").splitlines(),1)
                    if "UPDATE eaief_catalog.source_evidence SET authorized=false" in s]
    observed = {}
    def trace(frame,event,arg):
        if frame.f_code.co_filename != str(driver):
            return None
        if event=="line" and frame.f_lineno==source_line:
            observed["before_source_withdrawal"] = monotonic_ns()
        if event=="call" and frame.f_code.co_name=="check":
            case = frame.f_locals["case"]
            if case.endswith("/persisted invalidation from current authorization"):
                assert frame.f_locals["got"] is True
                observed[case.split("/")[0]]=monotonic_ns()
        return trace
    out = folder/("round-"+str(round_number).zfill(2))
    assert not out.exists()
    harness = runpy.run_path(str(driver))["run"]
    sys.settrace(trace)
    try:
        harness(ROOT/".runtime/verified",Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin",out)
    finally:
        sys.settrace(None)
    assert set(observed)=={"before_source_withdrawal","none","partial","mature"}
    checks = [json.loads(l) for l in (out/"checks.jsonl").read_text(encoding="utf8").splitlines()]
    assert all(r["passed"] for r in checks)
    with closing(sqlite3.connect((out/"relation-state.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        log = db.execute("SELECT count(DISTINCT ns) FROM invalidations").fetchone()[0]
    assert log==3
    start = observed["before_source_withdrawal"]
    write(out/"propagation.json",dict(round=round_number,clock=observed,
          seconds={k:(observed[k]-start)/1e9 for k in ("none","partial","mature")},
          independent_source=ref(out/"pg-source-observer.json"),consumer=ref(out/"relation-state.sqlite"),
          functional=ref(out/"checks.jsonl"),count=len(checks)))


if __name__=="__main__":
    run(int(sys.argv[1]))
