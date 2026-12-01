"""Run existing isolated interface observations on the reference package selected by installation evidence."""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic, content, decode, encoded, read, ref, require, sha256
from system_platform_trial import harness
from system_source_trial import fixture


def run(node, validator):
    ledger_ref = decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    ledger = read(ledger_ref)
    candidate = ledger["reference_candidate"]
    release = read(ledger["installation_review"])
    require(release["candidate"]==candidate and release["status"]=="INSTALLED_REFERENCE","Invalid installed target")
    base = d.RUN/"retests"/candidate["sha256"][:16]/node
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out = base/("attempt-%03d" % (len(list(base.glob("attempt-*")))+1))
        out.mkdir()
    source = node=="CHECK-P02"
    original = (d.RUN/"source-identity/attempt-003" if source else
                d.RUN/"platform"/node/("attempt-001" if node=="W08-T03" else "attempt-002"))
    initial = ref(original/"registration.json")
    earlier = read(initial)
    scopes = ("ENTRY-I-IDENTITY","ENTRY-I-SOURCE") if source else ("S-SCOPE-"+node,)
    held = {key:ledger["nodes"][key]["receipt"] for key in scopes if ledger["nodes"][key]["state"]=="AUTO_ADMITTED"}
    require(set(held)==set(scopes),"Current candidate scope unavailable")
    start = datetime.now(timezone.utc)
    inputs = dict(earlier["inputs"],candidate=candidate,runner=ref(Path(__file__).resolve()))
    for link in inputs.values():
        content(link)
    plan=dict(revision=d.REVISION,baseline_sha256=ledger["baseline"],candidate=candidate["sha256"],operation=node,
              inputs=inputs,prior_protocol=initial,isolation=earlier["isolation"],expected=earlier["expected"],
              data_origin="SYNTHETIC",created_at=start.isoformat(),ledger=ledger_ref,scopes=held)
    plan.update({"from":start.isoformat(),"until":(start+timedelta(minutes=30)).isoformat()})
    if source:
        plan["limits"]=earlier["limits"]
    atomic(out/"registration.json",encoded(plan))
    closing=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        if source:
            with TemporaryDirectory(prefix="eaief-reference-source-") as temp, ZipFile(d.ROOT/candidate["path"]) as archive:
                home=Path(temp).resolve()
                for member,pin in decode(archive.read("inventory.json")).items():
                    target=(home/member).resolve()
                    raw=archive.read(member)
                    require(target.is_relative_to(home) and sha256(raw).hexdigest()==pin,"Wrong packaged dependency")
                    target.parent.mkdir(exist_ok=True,parents=True);target.write_bytes(raw)
                fixture.execute(home,out,plan)
            closing["audit"]=ref(out/"audit.json")
        else:
            harness.CANDIDATE=d.ROOT/candidate["path"]
            closing["observed"]=harness.report(out,validator) if node=="W08-T03" else harness.host(out)
        closing["outcome"]="OBSERVED"
    except BaseException as exc:
        closing.update(outcome="ERROR",error=str(exc))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**closing,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node",choices=["W08-T03","W11-T03","CHECK-P02"])
    parser.add_argument("--validator",type=Path,default=Path(sys.executable))
    args=parser.parse_args()
    run(args.node,args.validator)
