"""Reassess the originally permitted engineering subject and both independent native run archives."""
from zipfile import ZipFile
from observe import ROOT, ARCHIVE, OUT, src, load, now, write, digest

E=ROOT/"evidence/W12-A10"
original=E/"attempt-002"
review=E/"independent-baselines-002"
target=next((ROOT/"evidence/admission/project-development/dispatch").rglob("S-SCOPE-W12-A10-target.json"))
given=load(original/"manifest.json")
exam=load(review/"review.json")
assert digest(original/"manifest.json")==exam["subject_sha256"]
for name,h in given["raw"].items():
    assert digest(original/name)==h
rounds=ARCHIVE/"integration/report-rounds-001"
rm=load(rounds/"manifest.json")
assert (rm["distinct_source_watermarks"],rm["team_workbooks"],rm["dbt_outcomes"],rm["mismatched_keyed_datasets"])==(30,60,270,0)
for name,h in rm["artifacts"].items():
    assert digest(rounds/name)==h
    with ZipFile(rounds/name) as z: assert z.testzip() is None
owner=ARCHIVE/"owner-local-cases-003"
for name,h in load(owner/"manifest.json")["raw"].items():
    assert digest(owner/name)==h
rows=[]
criteria={
    "P":"Feature branch and exact commit, dbt tests/lineage, keyed source vs workbook, failed build/absent release authorization, independent accepted local release image.",
    "N":"Repository changes refused before compilation, no source marker changes, invalid grain/parameter rejected, unregistered target refused before dispatch, empty target journal.",
    "R":"Changed RDL invalidates exact approval, restored old build cannot reuse stale authorization, independent CI and target readback show no publication."}
for n, count in zip("PNR",(27,25,26)):
    key="T-AC10-"+n
    a,b=original/key/"actual.json",review/"replay"/key/"actual.json"
    for path in (a,b):
        q=load(path)
        assert len(q["checks"])==count and all(r["passed"] and r["actual"]==r["expected"] for r in q["checks"])
        if n=="P":
            assert q["outcomes"]["permitted_sim_target"] and q["final_target"]["active"] and q["final_target"]["images"]
        else:
            assert q["final_target"]==q["initial_target"]
    rows.append(dict(node="SYS-"+key,system_case=key,verdict="PASS_NAMED_REFERENCE_ENGINEERING",criteria=criteria[n],
                     checks=count,raw=src(a),independent_replay=src(b),commit=q["commit"]))
write(OUT/"ac10-reassessment.json",dict(node="W12-A10",observed_at=now(),reviewer="Codex /root/fullf4",
      disposition="PASS_NAMED_REFERENCE_ENGINEERING",subject=dict(candidate=src(target),execution_permit=src(original/"permit.json"),
      original_result=src(original/"manifest.json")),prior_review=src(review/"review.json"),prior_disposition=exam["status"],
      independently_checked=exam["count"],system_cases=rows,native_rounds=src(rounds/"manifest.json"),supplement=src(ARCHIVE/"owner-local-cases-review-001/review.json"),
      physical_release_and_restore=src(owner/"release-readback.json"),scope="Named isolated reference CI, synthetic source, dbt and native ReportViewer, physical release target and distinct reviewing identities.",
      limits="The source audit covers the registered synthetic sources. No external target was contacted. This disposition applies to this exact target and versions only.",formal_gate_signed=False))
