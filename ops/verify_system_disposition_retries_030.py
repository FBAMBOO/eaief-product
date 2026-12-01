"""Read native commit rows, signatures, active images and independent retry outcomes from 030."""
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, digest, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    area=OUT.parent/"remediation-030"
    folder=area/"engineering-retry"
    end=read(folder/"end.json")
    protocol=read(checked(end["registration"]))
    assert end["code"]==0 and protocol["registered_at"]<=end["started_at"]<=end["ended_at"]
    checked(protocol["candidate"]);checked(protocol["driver"])
    for bound in end["evidence"]:checked(bound)
    data=read(folder/"raw.json");rows=data["observations"]
    assert [r["step"] for r in rows]==protocol["sequence"] and data["model_receipts"]==0
    assert "no longer matches" in data["stale_readback"]
    replacement=data["replacement_check"]
    assert replacement["original_target"]!=replacement["replacement_target"] and replacement["commits"]==0
    assert "outside the current grant" in replacement["reason"]
    assert all(end["started_at"]<=r["start"]<=r["finish"]<=end["ended_at"] for r in rows)
    assert all(a["after"]==b["before"] for a,b in zip(rows,rows[1:]))
    assert [len(r["after"]["changes"]) for r in rows]==[0,1,1,2,2,2,2]
    assert [r["response"]["status"] for r in rows]==["refused","released","released","released","released","refused","refused"]
    assert rows[0]["before"]==rows[0]["after"] and rows[0]["response"]["kind"]=="PermissionError"
    assert rows[-2]["response"]["reason"]=="Superseded release approval"
    assert rows[-1]["response"]["kind"]=="PermissionError" and all("source" not in rows[n]["response"] for n in (0,5,6))
    with connection(folder/"releases.sqlite") as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        [(build_id,raw)]=db.execute("select id,manifest from build")
        assert digest(raw)==build_id and json.loads(raw)==data["manifest"]
        changes=list(db.execute("select seq,tenant,team,prior,next,verb,receipt from changes order by seq"))
        images={i:(binding,body) for i,binding,body in db.execute("select id,binding,content from image")}
        assert len(changes)==len(images)==2 and changes[0][3] is None and changes[1][3]==changes[0][4]
        assert list(db.execute("select tenant,team,id from active"))==[changes[-1][1:3]+(changes[-1][4],)]
    for index,(seq,tenant,team,prev,image,verb,receipt) in enumerate(changes):
        first,retry=rows[2*index+1:2*index+3]
        assert first["response"]["image"]==retry["response"]["image"]==image
        assert first["after"]==retry["before"]==retry["after"] and first["request"]==retry["request"]
        body=json.loads(receipt); req=body["approval"]
        assert req==first["request"] and (req["previous"],req["tenant"],req["team"],req["verb"],req["build"])==(prev,tenant,team,verb,build_id)
        assert len(set(data["public_keys"].values()))==2
        for role in ("ci","release"):
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(data["public_keys"][role])).verify(bytes.fromhex(body[role]),rfc8785.dumps(req))
        binding,content=images[image];img=json.loads(binding)
        assert digest(binding)==image and img["plan_ref"]==data["plan_ref"] and img["build"]==build_id
        assert digest(content)==img["output"]["sha256"]==first["response"]["readback_sha256"]==retry["response"]["readback_sha256"]
        assert img["version"]==req["watermark"] and img["output"]==data["manifest"]["outputs"][req["watermark"]+"/"+team]
    return immutable(area/"review/engineering-retry.json",dict(candidate=protocol["candidate"],program=ref(Path(__file__).resolve()),
        registration=end["registration"],execution=ref(folder/"end.json"),observations=ref(folder/"raw.json"),ledger=ref(folder/"releases.sqlite"),
        ignored_model_authorization=True,scoped_signed_releases=2,identical_retries=2,stored_changes=2,rejected_superseded=1,rejected_withdrawn=1,
        stale_image_readback="refused",replacement_target="rejected_with_zero_commits",model_requests=0,scope="Two isolated revisions of the real report target, distinct verified signatures and exact readback; serial idempotency and later authority change on the explicitly bound service API."))


if __name__=="__main__":
    print(verify())
