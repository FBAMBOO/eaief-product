"""Rerun formal CASE-04, its separate descriptive child and the original waiver suite."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_finding_f13 as original
import system_release_018_cards as cards
from reference_dispatch import content, ref, read
from system_dispatch import frozen_file, encoded, stamp


def run(release):
    base = original.BASE
    installation = ref(base/"review"/("installed-reference-"+release+".json"))
    candidate = read(installation)["candidate"]
    package=original.ROOT/candidate["path"]
    cert=ref(base/"review/remaining-findings-018-scope.json")
    original_plan=read(cert)["registration"]
    plan=read(original_plan)
    ledger=read(ref(base/"dispatch/current.json"))["ledger"]
    assert not read(ledger)["nodes"]["W12-F13"]["waiting_on"]
    output=package.parent.parent/"scoped-task"/"run-001"
    output.mkdir(parents=True,exist_ok=True)
    if (output/"end.json").is_file():
        for pin in read(ref(output/"end.json"))["raw"]:
            content(pin)
        return
    reg=frozen_file(output/"protocol.json",encoded(dict(revision=plan["revision"],candidate=candidate,
        installation=installation,registered_at=stamp(),ledger=ledger,criterion=original_plan,data=plan["data"],
        gate_protocol=ref(cards.registration("gates")),runner=ref(Path(__file__).resolve()),
        original_runner=ref(original.SELF),gate_runner=ref(cards.SELF),expected=plan["expected"])))
    start=stamp()
    with TemporaryDirectory(prefix="eaief-scoped-case-") as temp:
        home=Path(temp).resolve()
        cards.candidate_env.CANDIDATE=package
        cards.candidate_env.stage(home,"trial")
        proc=subprocess.run([original.SERVICE,"-I","-B","-X","utf8",original.SELF,"child",home,output],
                            cwd=original.ROOT,capture_output=True,timeout=390)
        (output/"case.log").write_bytes(proc.stdout+proc.stderr)
    cards.PKG=package
    gate=cards.worker("gates",output)
    raw=[ref(p) for p in sorted(output.rglob("*")) if p.is_file()]
    frozen_file(output/"end.json",encoded(dict(registration=reg,candidate=candidate,started_at=start,
        ended_at=stamp(),case_exit=proc.returncode,gates=gate,raw=raw)))
    assert proc.returncode==0 and gate=="OBSERVED"


if __name__=="__main__":
    run(sys.argv[1])
