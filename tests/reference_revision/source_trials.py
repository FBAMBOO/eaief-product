"""Run an admitted source-class instance from its own receipt, then capture both native boundaries."""
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import gettempdir

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from assess_reference_admission import OUT, REV, REVIEWER, content, read, ref, write


def run(key):
    directory=OUT/"w04-sources-004"
    asset=read(directory/"asset-boundary-r2.json")
    lane=asset["scopes"][key]
    entry=lane["entry"]
    auth=ref(directory/(entry+"-authorization.json"))
    decision=json.loads(content(auth))
    grant=decision["grant"]
    kind=lane["kind"]
    out=directory/"observations"/key
    def checkpoint():
        ledger=read(REV/"dispatch/current.json")["ledger"]
        state=json.loads(content(ledger))["nodes"]
        permit=state[entry]
        stamp=datetime.now(timezone.utc).isoformat()
        assert grant["from"]<=stamp<grant["until"] and permit["state"]=="ACCEPTED" and permit["subject"]==decision["subject"]
        assert state[key]["state"]=="READY"
        return dict(node_id=key,permit=entry,receipt=permit["receipt"],central_ledger=ledger,authority=auth,checked_at=stamp,
                    target_sha256=grant["candidate"]["sha256"],entry_source_subject=ref(directory/"ENTRY-I-SOURCE.json"))
    start=checkpoint()
    out.mkdir(parents=True,exist_ok=False)
    write(out/"start.json",start)
    for f,pin in asset["source_candidate_hashes"].items():
        content(dict(path=f,sha256=pin))
    for f in (asset["source_native_implementation"],asset["source_setup"],asset["runner"],lane["adapter"],grant["candidate"],grant["oracle"]):
        content(f)
    pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    command=[sys.executable,"-I","-B","-X","utf8",str(ROOT/asset["runner"]["path"]),kind,str(ROOT/".runtime/verified"),str(pg),str(out/"result")]
    run=subprocess.run(command,encoding="utf8",errors="replace",capture_output=True,timeout=300)
    write(out/"command.json",dict(command=command,exit_code=run.returncode,stdout=run.stdout,stderr=run.stderr))
    run.check_returncode()
    checks=read(out/"result/checks.json")
    raw=read(out/"result/native.json")
    assert all(test["passed"] and test["expected"]==test["actual"] for test in checks)
    assert [r[3:] for r in raw["native_events"]]==[[1,"put"],[2,"delete"]]
    end=checkpoint()
    write(out/"finish.json",end)
    context={k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
    permit=write(out/"execution-permit.json",dict(**context,start=start,finish=end,authority=auth))
    submitted=write(out/(key+".json"),dict(node=key,producer=REVIEWER,environment="ISOLATED_REFERENCE",candidate=grant["candidate"],
         dataset_manifest=ref(directory/"asset-boundary-r2.json"),data_origin="SYNTHETIC",operations=grant["operation"],
         execution_permit=permit,source_instance=lane["instance"],native=ref(out/"result/native.json"),observations=ref(out/"result/checks.json"),
         command=ref(out/"command.json"),supported_scope=lane["source_limit"]))
    print(key,len(checks),submitted["sha256"])


if __name__=="__main__":
    run(sys.argv[1])
