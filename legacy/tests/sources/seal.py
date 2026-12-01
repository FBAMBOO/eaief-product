"""Seal an executed scoped product trial against the actual case dispatch and frozen inputs."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def seal(root,node,out,components,scope,replay):
    dispatch=root/"evidence/admission/project-development/dispatch"
    current=json.loads((dispatch/"current.json").read_bytes())
    registry=json.loads((dispatch/current["registry"]["path"]).read_bytes())["records"]
    ready=json.loads((dispatch/current["dispatch"]["path"]).read_bytes())["ready_product_cards"]
    accepted=None
    accepted_digest=None
    if node not in ready:
        record=registry.get(node,{})
        if record.get("status")!="ACCEPTED":
            raise ValueError("Product task is not currently eligible")
        original=json.loads((dispatch/"additions"/(node+".json")).read_bytes())["technical"]
        path=root/next(row["subject"] for row in original if row["node"]==node)
        accepted_digest=digest(path)
        if accepted_digest!=record["subject_sha256"]:
            raise ValueError("Cannot verify the recorded original subject")
        accepted=json.loads(path.read_bytes())
        if any(accepted["components"].get(name)!=digest(root/name) for name in components):
            raise ValueError("Read-only replay requires the accepted component bytes")
    inputs=root/".runtime/verified"
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    card=next(c for c in dag["nodes"] if c["id"]==node)
    checks=[json.loads(line) for line in (out/"checks.jsonl").read_text(encoding="utf8").splitlines()]
    if not checks or any(c["passed"] is not True for c in checks):
        raise ValueError("Unverified assertions")
    result=dict(node_id=node,producer_id="Codex /root/baselines",at=datetime.now(timezone.utc).isoformat(),
                ready_registry=current["registry"],operation=card["detail"]["scope_requirements"]["exact_operation"],
                upstream_subjects={key:registry[key]["subject_sha256"] for key in card["deps"]},
                components={name:digest(root/name) for name in components},
                inputs={name:digest(inputs/name) for name in card["detail"]["inputs"]},
                evidence={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file()},
                assertions=len(checks),passed=len(checks),scope=scope,replay=replay)
    if accepted is not None:
        result.update(mode="READ_ONLY_REPLAY",accepted_subject_sha256=accepted_digest,
                      full_recorded_suite=set(components)==set(accepted["components"]) and len(checks)==accepted["assertions"])
        result["observed_registry"]=result.pop("ready_registry")
    with (out/"manifest.json").open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(node,digest(out/"manifest.json"))
