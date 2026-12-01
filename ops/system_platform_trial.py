"""Run the available reporting and host adapters on a clean candidate using isolated synthetic fixtures."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic, decode, encoded, read, ref, require
sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
import platform_qualification as harness


def run(node, validator):
    folder = d.RUN/"platform"/node
    folder.mkdir(parents=True,exist_ok=True)
    with d.case_writer(folder):
        out = folder / ("attempt-%03d" % (len(list(folder.glob("attempt-*")))+1))
        out.mkdir()
    active = decode(d.old.ACTIVE.read_bytes())
    current = decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger = read(current)
    scope = ledger["nodes"]["S-SCOPE-"+node]
    require(active["candidate_sha256"] == ledger["baseline"] and ledger["revision"] == d.REVISION
            and scope["state"] == "AUTO_ADMITTED", "No isolated dispatch scope")
    harness.CANDIDATE = d.old.RUN/"reference-product-013/EAIEF-REF.zip"
    is_host = node == "W11-T03"
    experiment = d.ROOT/("tests/agent/control_modes.py" if is_host else "tests/reference_revision/report_lifecycle.py")
    oracle = d.old.RUN/"admission"/("vendor-chat-008" if is_host else "w08-platform-004")
    data = next(p for p in (oracle/"fixture.json",d.old.RUN/"admission/data-manifest.json") if p.exists())
    expected = (dict(transport_mode_cells=12,mode_assertions="all",external_sends=0,external_cost=0) if is_host else
                dict(distinct_watermarks=30,physical_deliveries=66,rollbacks=30,fabric_offline=["parse","compile"],external_cost=0))
    pre = dict(revision=d.REVISION,baseline_sha256=ledger["baseline"],created_at=d.stamp(),ledger=current,
               scope=scope["receipt"],operation=node, candidate=ref(harness.CANDIDATE)["sha256"],
               inputs=dict(candidate=ref(harness.CANDIDATE),dataset=ref(data),runner=ref(Path(__file__).resolve()),
                           harness=ref(Path(harness.__file__)),experiment=ref(experiment)),
               data_origin="SYNTHETIC",isolation="temporary local runtimes, synthetic source, offline adapter, loopback receivers",
               expected=expected)
    atomic(out/"registration.json",encoded(pre))
    result = dict(started_at=d.stamp(),registration=ref(out/"registration.json"))
    try:
        result["observed"] = harness.host(out) if is_host else harness.report(out,validator)
        result["outcome"] = "OBSERVED"
    except BaseException as exc:
        result.update(outcome="ERROR",error=str(exc))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**result,ended_at=d.stamp())))
    print(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node",choices=("W08-T03","W11-T03"))
    parser.add_argument("--validator",type=Path,default=Path(sys.executable))
    args = parser.parse_args()
    run(args.node,args.validator)
