"""Build the deterministic CAP-04 workspace overlay against the exact registered owner decision."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
PRIOR=HERE.parent/"W12-T08"
GOV=ROOT/"evidence/admission/project-development/f4-remediation"
PACKET="130b12635ad804f944349c5a2cbf3ec6fad77faa4b00541a550af7ec580881da"
RECEIPT="4394029efeb3acf39bbf502dda72c931b1a7deb78369667ed9f64dbddb6da720"
RESPONSE="fceed95b7f2b1a8bee6dfc4d105cfd3fdb9300590dd44be9a6d1fd9df70870f2"
TARGET="ba3f7cdefb752f207a147a18320cd97190421e251b0711a8811ecb2885cac035"


def digest(data):
    return sha256(data).hexdigest()


def pinned(path,pin):
    data=path.read_bytes()
    if digest(data)!=pin:raise ValueError("Changed approved component "+str(path))
    return data


def build():
    packet=json.loads(pinned(GOV/"packets"/(PACKET+".json"),PACKET))
    pin=json.loads(pinned(GOV/"decisions"/(RECEIPT+".json"),RECEIPT))
    for kind in ("response","source","review"):
        pinned(ROOT/pin[kind]["path"],pin[kind]["sha256"])
    response=json.loads(pinned(ROOT/pin["response"]["path"],RESPONSE))
    item,=packet["items"]
    if item["target_sha256"]!=TARGET or response["packet_sha256"]!=PACKET or response["decisions"]!=[
            dict(node_id="W12-T08",target_sha256=TARGET,decision="APPROVE")]:
        raise ValueError("The owner response does not approve this exact remediation")
    registry=json.loads(pinned(GOV.parent/"dispatch"/pin["registry"]["path"],pin["registry"]["sha256"]))["records"]
    if any(registry[k]["subject_sha256"]!=v for k,v in item["prior_affected_subjects"].items()):
        raise ValueError("The approved base subjects differ")
    for f in item["files"]:pinned(ROOT/f["path"],f["sha256"])
    previous=json.loads(pinned(PRIOR/"build.json","beac99c332e63b35041a314a6bb22fec3a60ba1e6ec0d87d85e0c00c48423b29"))
    inherited=dict(previous["base_components"])
    for name in ("tests/context/native_model.py","tests/context/context_fixture.py","tests/planning/capability_fixture.py",
                 "tests/validation/validation_fixture.py","tests/registry/fixture.py","tests/catalog/source_fixture.py",
                 "integrations/20261126/W12-T08/build.json"):
        inherited[name]=digest((ROOT/name).read_bytes())
    for name,p in inherited.items():pinned(ROOT/name,p)
    pinned(PRIOR/"overlay.zip",previous["archive_sha256"])
    with ZipFile(PRIOR/"overlay.zip") as old:
        members={"prior_overlay.py":old.read("overlay.py"),"resource_candidate.py":old.read("resource_candidate.py")}
    members.update({key:(HERE/key).read_bytes() for key in ("overlay.py","context_service.py","bindings.py","sample.json","sample-gold.json")})
    dag_pin="ef9edd2e2c00130a31c26829197d5c2255f697b5b3d0db9298ac3a21cfd974a5"
    dag=json.loads(pinned(ROOT/".runtime/verified/plan/dispatch/dag.json",dag_pin))
    definition=next(row["detail"]["case_spec"] for row in dag["nodes"] if row["id"]=="W12-T08")
    if (definition["id"],definition["capability"])!=("CASE-04","CAP-04"):raise ValueError("Frozen policy declaration differs")
    members["policy-definition.json"]=json.dumps(dict(dag_sha256=dag_pin,node_id="W12-T08",
        field="detail.case_spec.context_v1.policy_epoch",business_version=definition["context_v1"]["policy_epoch"]),
        sort_keys=True,separators=(",",":")).encode()
    approved=item["files"][0]
    members["resource_context.py"]=pinned(ROOT/approved["path"],approved["sha256"])
    with ZipFile(HERE/"overlay.zip","w") as archive:
        for key,body in sorted(members.items()):
            info=ZipInfo(key,date_time=(1980,1,1,0,0,0));info.create_system=3;info.external_attr=0o100644<<16
            archive.writestr(info,body,compress_type=ZIP_DEFLATED,compresslevel=9)
    lock=dict(schema="eaief-isolated-workspace-build-v1",node_id="W12-T08",producer_id="Codex /root/platform",
              archive="overlay.zip",archive_sha256=digest((HERE/"overlay.zip").read_bytes()),launcher_sha256=digest((HERE/"launch.py").read_bytes()),
              archive_members={k:digest(v) for k,v in sorted(members.items())},base_components=inherited,
              owner_decision_sha256=RESPONSE,registration_sha256=RECEIPT,packet_sha256=PACKET,approved_target_sha256=TARGET,
              affected_prior_subjects=item["prior_affected_subjects"],superseded_test_object=item["failed_subject"],
              existing_permit_for_prior_version=item["existing_permit"],formal_retest_requires_new_bound_permit=True,
              entry="launch.py serve | open | query | action",scope=item["limits"])
    out=HERE/"build.json";out.write_bytes((json.dumps(lock,indent=2,ensure_ascii=False,sort_keys=True)+"\n").encode())
    print(digest(out.read_bytes()),lock["archive_sha256"],len(inherited))


if __name__=="__main__":build()
