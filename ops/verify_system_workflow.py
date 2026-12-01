"""Verify the 015 post-run workflow comparison and replay on disposable copies of the signed source effects."""
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,checked,digest,ref,save

def verify():
    path=OUT.parent/"operations/015/workflow-readback.json";d=read(path); inputs=[]
    with ZipFile(checked(d["candidate"])) as z:
        prior=read(checked(d["reused"]))["sources"]
        assert len(d["component_match"])==9 and all(digest(z.read(n))==sha==prior[n] for n,sha in d["component_match"].items())
    verifier=checked(d["independent_program"])
    sys.path.insert(0,str(verifier.parent))
    from independent_engines import audit
    assert Path(sys.modules[audit.__module__].__file__).resolve()==verifier
    with TemporaryDirectory(prefix="eaief-p07-independent-") as work:
        for name,item in d["originals"].items():
            out=Path(work)/name
            out.parent.mkdir(parents=True,exist_ok=True);copyfile(checked(item),out);inputs.append(item)
        measured=audit(Path(work))
    compare=read(checked(d["fresh"]))
    assert measured==d["replay"] and compare["direct"]==compare["temporal"]==compare["expected"]
    assert compare["wall_seconds"]==d["paired_product_seconds"]<300
    counts={}
    for name,entry in d["regressions"].items():
        manifest=checked(entry["record"]); z=read(manifest)
        if name=="lifecycle":continue
        controls=manifest.parent/"checks.json"
        pin=(z.get("files") or z["evidence"])["checks.json"]
        assert ref(controls)["sha256"]==pin
        raw=read(controls);assert len(raw)==entry["assertions"] and all(q["actual"]==q["expected"] and q.get("passed",True) for q in raw)
        counts[name]=len(raw);inputs.extend([entry["record"],ref(controls)])
    return save("workflow-readback-015",dict(candidate=d["candidate"],source=ref(path),raw=inputs,recalculator=ref(Path(__file__).resolve()),archive_recalculator=ref(verifier),
            results=measured,regression_counts=counts,scope="240 historical paired failures / 480 process exits bound only to the nine unchanged components, plus two fresh 015 native Direct and Temporal paths and their Ed25519 source effects. Prior 240 pairs are not new executions. This is a supplemental technical review; the post-run summary supplies no new preregistered full release gate."))
if __name__=="__main__":print(verify())
