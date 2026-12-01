"""Verify the archived receipt can be displayed while live starts still require the exact original source."""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from f4_integrations import available, approved_item, verify, ARCHIVED_COMPONENTS
from build_confirmation import render

def run(destination):
    builds=available(ROOT,datetime.now(timezone.utc),receipt_history=True)
    build=builds["W12-T08"]
    item=approved_item(build["node_id"],receipt=build["authority_sha256"],target=build["approved_target_sha256"])
    verify(build,item,receipt_history=True)
    manifest=json.loads((ROOT/build["manifest"]["path"]).read_bytes())
    drift=[dict(path=p,registered=s,checkout=sha256((ROOT/p).read_bytes()).hexdigest()) for p,s in manifest["base_components"].items()
           if sha256((ROOT/p).read_bytes()).hexdigest()!=s]
    assert drift and all((r["path"],r["registered"]) in ARCHIVED_COMPONENTS for r in drift)
    try:
        verify(build,item)
    except ValueError as exc:
        assert str(exc)=="register reference original document discrepancy"
    else:
        raise AssertionError("A historical receipt was accepted for changed checkout bytes")
    web=render().encode("utf8")
    assert web==(ROOT/"evidence/admission/confirmation-workbench.html").read_bytes()
    result=dict(registered_subject=build["manifest"],different_working_files=drift,archived_receipt_verified=True,
                live_candidate_matches_prior_permit=False,workbench_sha256=sha256(web).hexdigest())
    with destination.open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(result["workbench_sha256"],len(drift))

if __name__=="__main__":
    run(Path(sys.argv[1]))
