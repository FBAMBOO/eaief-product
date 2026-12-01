"""Reconcile unchanged workflow components, old paired disturbances and new local runs."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations as trial


def verify():
    sys.path.insert(0,str(trial.ROOT/"tests/workflow"))
    from independent_engines import audit
    work=trial.OUT/"015"
    prior=trial.ROOT/"evidence/W03-T03/attempt-001"
    pair=work/"workflow-engines"
    historical=trial.read(prior/"manifest.json")
    candidate=work/"candidate/EAIEF-REF.zip"
    with ZipFile(candidate) as archive:
        inventory=json.loads(archive.read("inventory.json"))
    matched={}
    for name,pin in historical["sources"].items():
        if name.startswith("src/") or name=="tests/workflow/short_worker.py":
            assert inventory[name]==pin==trial.ref(trial.ROOT/name)["sha256"]
            matched[name]=pin
    linked={}
    class RawRuns:
        def __truediv__(self, name):
            if name.startswith("frozen-pairs/"):
                path=prior/name
            else:
                assert name.startswith("product-comparison/")
                path=pair/name.removeprefix("product-comparison/")
            linked[name]=trial.ref(path)
            return path
    verified=audit(RawRuns())
    compare=trial.read(pair/"comparison.json")
    assert compare["direct"]==compare["temporal"]==compare["expected"]
    assert compare["wall_seconds"]<300
    controls={}
    for directory,n,field in (("workflow-budget",54,"checks"),("short-workflow",46,"checks"),("lifecycle",260,"assertions")):
        path=work/directory/"manifest.json"
        manifest=trial.read(path)
        assert manifest[field]==n
        controls[directory]=dict(assertions=n,record=trial.ref(path))
    result=dict(candidate=trial.ref(candidate),baseline=trial.ref(trial.BASE),at=trial.utc(),
                script=trial.ref(Path(__file__).resolve()),independent_program=trial.ref(trial.ROOT/"tests/workflow/independent_engines.py"),
                producer="Codex /root/revision5, command invocation; fixture manifests preserve their original script metadata.",
                reused=trial.ref(prior/"manifest.json"),component_match=matched,originals=linked,
                fresh=trial.ref(pair/"comparison.json"),paired_product_seconds=compare["wall_seconds"],
                replay=verified,regressions=controls,coverage="Synthetic local marker, two matched direct and Temporal workflows, 240 pre-existing matched crash pairs; dedicated local short workflow and budget re-executed. All confirmed effects independently reconciled. Remote provider/site reliability is a separate domain.")
    path=work/"workflow-readback.json"
    trial.save(path,result)
    print(trial.ref(path))


if __name__=="__main__":
    verify()
