"""Rebuild the deterministic overlay and bind its inherited product code and originating approval."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
PACKET=ROOT/"evidence/admission/project-development/f4-remediation/packet.json"
EXPECTED_PACKET="c73e119787a06b98ffa87d2e6148114f9288de016ab1c84cb9513546c22d0dca"
DECISION="06390db5831e36109e2678a8086745d4e955ea8cabbe67f1d388caf39caf6c9f"
REGISTRATION="77f1788528cac3b51a03bf25d64cbf3c938d56e0dd0ab1afb5d388c1df946ed6"


def sha(path):return sha256(path.read_bytes()).hexdigest()


def run():
    if sha(PACKET)!=EXPECTED_PACKET:raise ValueError("Wrong approval packet")
    item=next(i for i in json.loads(PACKET.read_bytes())["items"] if i["node_id"]=="W12-T08")
    receipt=PACKET.parent/"decisions"/(REGISTRATION+".json")
    if sha(receipt)!=REGISTRATION:raise ValueError("Changed project development receipt")
    registered=json.loads(receipt.read_bytes())
    for key in ("response","source","review"):
        ref=registered[key]
        if sha(ROOT/ref["path"])!=ref["sha256"]:raise ValueError("Changed original development decision or evidence")
    reply=json.loads((ROOT/registered["response"]["path"]).read_bytes())
    approval=next(r for r in reply["decisions"] if r["node_id"]=="W12-T08")
    if registered["response"]["sha256"]!=DECISION or reply["packet_sha256"]!=EXPECTED_PACKET or approval!=dict(node_id="W12-T08",decision="APPROVE",target_sha256=item["target_sha256"]):
        raise ValueError("The owner decision does not approve this exact internal integration")
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    ref=registered["registry"]
    if sha(dispatch/ref["path"])!=ref["sha256"]:raise ValueError("Changed frozen starting registry")
    records=json.loads((dispatch/ref["path"]).read_bytes())["records"]
    if any(records[k]["subject_sha256"]!=v for k,v in item["prior_affected_subjects"].items()):
        raise ValueError("Prior affected subject differs from the approval packet")
    for row in item["files"]:
        if sha(ROOT/row["path"])!=row["sha256"]:raise ValueError("Approved candidate material changed")
    if sha(HERE/"resource_candidate.py")!=item["files"][0]["sha256"]:raise ValueError("Embedded evaluator differs from owner-approved bytes")
    paths=["resource_candidate.py","overlay.py","sample.json"]
    with ZipFile(HERE/"overlay.zip","w") as z:
        for name in sorted(paths):
            zi=ZipInfo(name,date_time=(1980,1,1,0,0,0))
            zi.create_system=3
            zi.external_attr=0o100644<<16
            z.writestr(zi,(HERE/name).read_bytes(),compress_type=ZIP_DEFLATED,compresslevel=9)
    # This build inherits the actual local product, native adapters, and the existing host's fixture constructors.
    files=set()
    for folder in ("src/eaief","adapters","ops/deploy"):
        for p in (ROOT/folder).rglob("*"):
            if p.is_file() and p.suffix in {".py",".sql",".html",".json"}:
                files.add(p)
    files.update((ROOT/"tests").rglob("*fixture.py"))
    files.update(ROOT/p for p in ("tests/sources/ingestion.py","tests/engineering/reports.py","tests/analytics/product.py",
        "tests/analytics/source_cases.py","experiments/W08/semantic_query.py","tests/workflow/short_worker.py"))
    lock=dict(schema="eaief-isolated-workspace-build-v1",node_id="W12-T08",producer_id="Codex /root/platform",
        archive="overlay.zip",archive_sha256=sha(HERE/"overlay.zip"),launcher_sha256=sha(HERE/"launch.py"),
        archive_members={p:sha(HERE/p) for p in paths},base_components={p.relative_to(ROOT).as_posix():sha(p) for p in sorted(files)},
        owner_decision_sha256=DECISION,packet_sha256=EXPECTED_PACKET,approved_target_sha256=item["target_sha256"],
        affected_prior_subjects=item["prior_affected_subjects"],superseded_test_object=item["failed_subject"],
        existing_permit_for_prior_version=item["existing_permit"],formal_retest_requires_new_bound_permit=True,
        entry="launch.py serve | open | query | action",scope=item["limits"])
    path=HERE/"build.json"
    path.write_bytes((json.dumps(lock,ensure_ascii=False,indent=2)+"\n").encode())
    print(sha(path),lock["archive_sha256"],len(files))


if __name__=="__main__":run()
