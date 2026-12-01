"""Bind independent native and full-entrypoint observations to an exact U06/U07 subject."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
pin=lambda p:sha256(p.read_bytes()).hexdigest()


def seal(subject,out,reason):
    candidate=json.loads(subject.read_bytes());replay=json.loads((out/"replay/manifest.json").read_bytes())
    controls=json.loads((out/"holdout/checks.json").read_bytes())
    failed=[r["case"] for r in controls if r["passed"] is not True]
    differences={k:{"original":p,"replay":replay["components"].get(k)} for k,p in candidate["components"].items() if replay["components"].get(k)!=p}
    if (differences and (not failed or set(differences)!={"src/eaief/ui/workspace.html"})) or candidate["assertions"]!=replay["assertions"]:
        raise ValueError("Replay differs from the candidate build or suite")
    result=dict(node_id=candidate["node_id"],subject_path=subject.relative_to(ROOT).as_posix(),subject_sha256=pin(subject),
                producer_id=candidate["producer_id"],reviewer_id="Codex /root/baselines",reviewed_at=datetime.now(timezone.utc).isoformat(),
                status="REWORK" if failed else "ACCEPTED",reason=reason,scope=candidate["scope"],replay_assertions=replay["assertions"],
                held_out=len(controls),failures=failed,shared_replay_differences=differences,evidence={p.relative_to(ROOT).as_posix():pin(p) for p in
                [out/"replay/manifest.json",out/"holdout/checks.json",ROOT/"tests/ui/independent_decisions.py"]})
    with (out/"review.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2);f.write("\n")
    print(result["status"],pin(out/"review.json"))


if __name__=="__main__":seal(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3])
