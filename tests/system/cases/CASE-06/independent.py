"""Adjudicate blinded predictions, native eligibility transitions and signed observations from read-only evidence."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT=Path(__file__).resolve().parents[4]
def read(p):return json.loads(p.read_bytes())
def sha(p):return sha256(p.read_bytes()).hexdigest()
def rows(p,statement,args=()):
    with closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute(statement,args).fetchall()


def run(subject,fresh,out):
    checks=[]
    def check(case,ok):
        checks.append(dict(check=case,passed=bool(ok)))
        if not ok:raise AssertionError(case)
    blind=ROOT/"evidence/W12-T10/independent-core-holdout-001"
    frozen=read(blind/"commitment.json")
    check("preregistered input and individually salted expected bytes",sha(blind/"inputs.json")==frozen["input_sha256"] and
          sha(blind/"revealed-expected.json")==frozen["salted_expected_sha256"])
    gold=read(blind/"revealed-expected.json")["outputs"]
    spec=next(r for r in read(ROOT/".runtime/verified/plan/tasks/session_cards.json")["tasks"] if r["id"]=="W12-T10")
    for label,folder in (("producer",subject.parent),("fresh",fresh)):
        def ck(case,ok):check(label+"/"+case,ok)
        mf=read(folder/"manifest.json")
        ck("source and original card",mf["runner_sha256"]==sha(Path(__file__).with_name("run.py")) and mf["node_id"]==spec["id"])
        for name,pin in mf["evidence"].items():ck("artifact "+name,sha(folder/name)==pin)
        trace=read(folder/"trace.json")
        expected=spec["case_spec"]["steps"]
        ck("21 frozen step observations",[(r["step"],r["oracle"]) for r in trace]==[(r["run_id"],r["expected_artifact_or_state"]) for r in expected])
        for item in trace:ck(item["step"],sha(folder/item["observation"])==item["sha256"])
        ck("separately authored blind task outcomes",json.dumps(read(folder/"predictions.json"),sort_keys=True)==json.dumps(gold,sort_keys=True))
        def obs(n):return read(folder/"observations"/f"RUN-{n:02d}.json")
        history=rows(folder/"knowledge.sqlite","SELECT state_revision,state,actor FROM history WHERE revision=2 ORDER BY state_revision")
        ck("segregated durable native lifecycle",history==[(1,"raw","author"),(2,"candidate","author"),(3,"verified","verifier"),(4,"accepted","business_approver"),(5,"active","publisher"),(6,"revoked","security")])
        ck("v1 remained ineligible",rows(folder/"knowledge.sqlite","SELECT state FROM history WHERE revision=1 ORDER BY state_revision")==[("raw",),("candidate",)])
        ck("wrong role and old approval rejected",obs(15)["self_approval"]["denied"] and obs(15)["old_approval"]["denied"])
        ck("copy existed at cutoff",rows(folder/"prior-index.sqlite","SELECT count(*) FROM projection")==[(1,)] and obs(17)["operational_read"]["denied"])
        ck("stale restores and caches cannot resurrect",all(rows(folder/f,"SELECT count(*) FROM projection")==[(0,)] for f in ("index.sqlite","reuse.sqlite"))
           and obs(20)["restore_count"]==0 and obs(20)["restored_read"]["denied"] and obs(20)["direct_read"]["denied"])
        ck("old context becomes invalid",obs(18)["reopen"]["denied"] and obs(18)["previous"]!=obs(18)["replacement"])
        actual=defaultdict(list)
        for lot,raw in rows(folder/"inventory-receipts.sqlite","SELECT lot,document FROM measurement"):
            doc=json.loads(raw)
            if doc.get("observed") is True and type(doc.get("count")) is int and doc["count"]>=0 and doc.get("unit")=="pieces":
                actual[lot].append(doc["count"])
        keyed=[["2026-11",lot,sum(values),len(values),sum(values)/len(values)] for lot,values in sorted(actual.items())]
        ck("native observations rebuilt by lot and measurement",keyed==read(folder/"inventory-validation.json")["gold"])
        v=obs(19)["original_validation"]
        args=tuple(v["validation"]["subject_ref"][x] for x in ("tenant","id","revision"))
        spec_raw,gold_raw=rows(folder/"validation-spec.sqlite","SELECT specification,gold FROM specification WHERE tenant=? AND id=? AND revision=?",args)[0]
        native_spec=json.loads(spec_raw)
        for side in ("artifact","reader"):
            body,sig=rows(folder/("validation-"+side+".sqlite"),"SELECT observation,signature FROM observation WHERE tenant=? AND id=? AND revision=?",args)[0]
            mark=json.loads(body)
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(native_spec["public_keys"][mark["issuer"]])).verify(sig,body)
            ck("M09 "+side+" independent signature, key and source rows",mark["rows"]==keyed and mark["subject_ref"]==v["validation"]["subject_ref"])
        db=folder/"native-authority.sqlite"
        meta,retired=rows(folder/"knowledge.sqlite","SELECT meta,body FROM documents WHERE revision=2")[0]
        body=rows(db,"SELECT original FROM source_objects WHERE tenant=? AND kind=? AND id=? AND revision=?",tuple(json.loads(meta)["claim_ref"]))[0][0]
        ck("native body matches original proposal and scope",retired is None and obs(14)["bound_knowledge"]==json.loads(meta)["content_digest"]=="sha256:"+sha256(body).hexdigest())
        for kind,body,sig in rows(db,"SELECT kind,statement,signature FROM attestations WHERE revision=2"):
            declaration=json.loads(body)
            public=rows(db,"SELECT public_key FROM principals WHERE tenant=? AND principal=? AND role=?",
                        ("site_east",declaration["signer"],declaration["signer"]))[0][0]
            Ed25519PublicKey.from_public_bytes(public).verify(sig,body)
            ck("actual "+kind+" source signed the complete versioned metadata",declaration["binding"]=="sha256:"+sha256(meta).hexdigest())
            if kind=="validation":ck("attached real M09 readback",declaration["native_validation_ref"]==v["reference"])
    review=dict(node_id=spec["id"],producer_id="Codex /root/baselines",reviewer_id="Codex /root/core",status="ACCEPTED",
                reviewed_at=datetime.now(timezone.utc).isoformat(),subject_path=subject.relative_to(ROOT).as_posix(),
                subject_sha256=sha(subject),checks=checks,count=len(checks),scope="Bounded signed CASE-06 scenario. Two fresh native runs and a preregistered blinded nine-question independent panel; enterprise deployment and official business gold remain separately gated.")
    (out/"review.json").write_text(json.dumps(review,indent=2,ensure_ascii=False)+"\n","utf8")
    print(len(checks),sha(out/"review.json"))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
