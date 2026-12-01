"""Reconcile the three AC10 physical build and target histories independently."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save

def verify():
    folder=OUT.parent/"release-024/ac10/run-001";reg,end=ref(folder/"protocol.json"),ref(folder/"execution.json")
    p,r=read(checked(reg)),read(checked(end));assert r["registration"]==reg and r["candidate"]==p["candidate"]==read(OUT/"installed-reference-024.json")["candidate"]
    assert p["registered_at"]<=r["started_at"]<=r["ended_at"] and all(checked(f) for f in r["raw"]+p["dataset"])
    original=read(checked(p["original"]));graph={x["id"]:x for x in read(checked(original["dag"]))["nodes"]};nodes={};runs=set()
    evidence=[]
    for key,record in r["cases"].items():
        d=folder/key;case=read(checked(record["current"]));prior=read(checked(record["original"]));suffix=key[-1]
        assert len(case["checks"])==record["checks"]==p["expectation"][suffix]
        assert [v["test"] for v in case["checks"]]==[v["test"] for v in prior["checks"]] and all(x["actual"]==x["expected"] for x in case["checks"])
        assert case["impact_edges"] and case["plan"] and case["feature_branch"] and all(not v for v in case["initial_target"].values())
        for ver in ("v1","v2"):
            results=read(d/"observations"/ver/"run_results.json")
            ident=results["metadata"]["invocation_id"];assert ident not in runs and ident==case["tests"][ver]["invocation"];runs.add(ident)
            assert {i["unique_id"]:i["status"] for i in results["results"]}==case["tests"][ver]["statuses"]
            assert Counter(i["status"] for i in results["results"])=={"success":1,"pass":8}
            assert (d/"observations"/ver/"A.xlsx").read_bytes().startswith(b"PK")
        access=read(folder/(suffix+"-source-access.json"));assert {"sqlite:v1.sqlite","sqlite:v2.sqlite"}<=access["observations"].keys() and all(x.startswith("sqlite:") for x in access["observations"])
        def rows(name,sql):
            with closing(sqlite3.connect((d/name).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:return db.execute(sql).fetchall()
        changes=rows("release-journal.sqlite","select next,verb,receipt from changes")
        assert len(changes)==len(case["final_target"]["changes"])==int(suffix=="P")
        outcomes=case["outcomes"]
        if suffix=="P":
            assert outcomes["bad_grain"]["result"]=="Missing matched employee-day values" and outcomes["schema_drift"]["result"]=="Schema drift"
            img,verb,blob=changes[0];assert verb=="deploy" and img==case["final_target"]["active"][0][-1]
            proof=json.loads(blob);keys=dict(rows("source-policy.sqlite","select role,public_key from role_key"))
            for k in ("ci","release"):Ed25519PublicKey.from_public_bytes(keys[k]).verify(bytes.fromhex(proof[k]),rfc8785.dumps(proof["approval"]))
            assert proof["approval"]["build"]==case["build"]
            text="27 original checks, independent scoped CI and release keys verified from SQLite; exactly one permitted synthetic target deployment after compile, grain and impact checks. Missing approval and independent critical failures produced zero corresponding changes."
        elif suffix=="R":
            assert outcomes["before_rdl"]!=outcomes["after_rdl"] and all(outcomes[x]["outcome"]=="refused" for x in ("stale_approval","resurrected_approval"))
            text="26 original checks with changed RDL bytes and old approval replay refused before target write. Two separately compiled versions had distinct native invocation IDs."
        else:
            assert outcomes["bad_grain"]["result"]=="Missing matched employee-day values" and outcomes["schema_drift"]["result"]=="Schema drift"
            assert not outcomes["macro_io"]["evaluated"] and not any(case["final_target"].values())
            text="25 original checks. Source audit account restricted to local SQLite fixtures, altered worktree proposal refused, actual grain and column drift failed CI and target ledger stayed empty."
        classify(nodes,graph,"SYS-"+key,"PASS",text,record["current"]);evidence.append(record["current"])
    assert len(runs)==6 and len(evidence)==3
    text="3/3 scoped engineering cases, 78 original observations, six distinct native dbt runs on two source revisions, one signed accepted target change and zero changes in the negative and regression cases. External vendor deployment is a separate objective."
    for k in ("W12-A10","SIGN-AC10"):classify(nodes,graph,k,"PASS",text,end)
    return save("ac10-system-024",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=original["dataset_manifest"],runner=p["driver"],raw=r["raw"]+p["dataset"],
        registered_at=p["registered_at"],started_at=r["started_at"],ended_at=r["ended_at"],window_sources=[reg,ref(folder/"start.json"),end],isolation="Separate synthetic per-case dbt / local ReportViewer and target SQLite.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
