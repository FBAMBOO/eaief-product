"""Execute both frozen recovery engines and the real Temporal wait/restart protocol on loopback."""
import argparse
import asyncio
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace


def hashfile(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(inputs,engine_home,out):
    root=Path(__file__).resolve().parents[2]
    with (root/"evidence/baselines/members.tsv").open(encoding="utf-8-sig") as f:
        anchors={r["source"]:r["sha256"] for r in csv.DictReader(f,delimiter="\t")}
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    detail=next(n["detail"] for n in dag["nodes"] if n["id"]=="X-SCOPE-W03-T03")
    names=list(detail["inputs"])+["E2/service/code/matched_workflows.py","E2/service/code/support.py",
        "E1/labs/service/code/crash_worker.py","E1/labs/service/code/temporal_trial.py","E1/labs/service/code/common.py"]
    pins={n:hashfile(inputs/n) for n in names}
    assert all(v==anchors[n] for n,v in pins.items())
    temporal=(engine_home/"bins/temporal.exe").resolve()
    assert hashfile(temporal)=="7217238f461165708632307548a1439897ed5f83defc636461bf5d62b31e0f68"
    out.mkdir(exist_ok=False,parents=True)
    dirs=[out/"matched",out/"waiting"]
    for d in dirs:d.mkdir()
    sys.path[:0]=[str(inputs/"E2/service/code"),str(inputs/"E1/labs/service/code")]
    import matched_workflows
    import temporal_trial
    args=SimpleNamespace(e1=inputs/"E1",work=engine_home,out=dirs[0])
    asyncio.run(matched_workflows.main(args))
    asyncio.run(temporal_trial.main(SimpleNamespace(out=dirs[1],bins=temporal.parent)))
    # Preserve raw process and workflow histories as gzip; replay writes fresh IDs
    # and timings, which are observations and are validated semantically.
    for d in dirs:
        for data in list(d.glob("*.jsonl"))+list(d.glob("*.log")):
            original=data.read_bytes()
            archive=data.with_suffix(data.suffix+".gz")
            archive.write_bytes(gzip.compress(original,mtime=0))
            assert gzip.decompress(archive.read_bytes())==original
            data.unlink()
    paired=json.loads((dirs[0]/"metrics.json").read_bytes())
    waiting=json.loads((dirs[1]/"temporal-metrics.json").read_bytes())
    assert paired["paired_state_and_safety"] and paired["pairs"]==240 and waiting["failed"]==0
    assert waiting["restored_source_count"]==1 and waiting["server_kill_restart_workflow_result"]=="verified"
    probe=dict(node_id="X-SCOPE-W03-T03",producer_id="Codex /root/baselines",source={"experiments/W03/engines.py":hashfile(Path(__file__))},
        inputs=pins,temporal_sha256=hashfile(temporal),python=sys.version,paired=paired,wait=waiting,scope=detail["operation"],
        evidence={p.relative_to(out).as_posix():hashfile(p) for p in out.rglob("*") if p.is_file()},
        limits="Local Temporal dev server and SQLite only; business waiting durations, site failure domains, operations costs and RTO need Q04/Q09/Q11.",
        alternative="Retain the simpler transactional queue for bounded work; persistent Temporal history can serve independently demonstrated long waits.",
        rollback="Keep original source-receipt and intent keys, replay current generation, and suspend uncertain effects.",
        requested_criteria=detail["acceptance"],formal_acceptance=False)
    (out/"manifest.json").write_text(json.dumps(probe,indent=2,ensure_ascii=False),encoding="utf8")
    print("X-SCOPE-W03-T03",paired["pairs"],waiting["trials"])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("inputs","engine_home","out"):p.add_argument(name,type=Path)
    args=p.parse_args()
    main(args.inputs.resolve(),args.engine_home.resolve(),args.out.resolve())
