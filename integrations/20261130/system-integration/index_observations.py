"""Index reproducible local observations by frozen DAG node, with per-file hashes and formal dependencies."""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import gzip
import json
import sys

ROOT=Path(__file__).resolve().parents[3]
DAG=ROOT/".runtime/verified/plan/dispatch/dag.json"

def read(p):return json.loads(p.read_bytes())
def digest(p):return sha256(p.read_bytes()).hexdigest()

def build(root):
    topics={}
    def add(keys,dirs,observed,pending):
        rows=([dirs] if isinstance(dirs,str) else dirs)
        for f in rows:
            p=root/f
            if not p.exists() or (p.is_dir() and not any(p.iterdir())):raise FileNotFoundError(p)
        for key in keys.split():topics[key]=dict(evidence=rows,local_observation=observed,remaining_external=pending,formal_decision=None)
    ids=["S01","S02","S03","S04","S05","S11"]
    external="Name, example, tenant, data/operation licence, item by item receipt and independent source owner."
    add("W04-I01",[k+"-001" for k in ids],"Six independent local source classes each have 9 Item source, authorization, current snapshot, and actual deletion event check.",external)
    for i,kind in enumerate(ids,2):
        rows=read(root/(kind+"-001")/"checks.json");assert len(rows)==9 and all(r["passed"] for r in rows)
        add("W04-I0"+str(i),kind+"-001",kind+"Synthetic source drop/ delete, permissions, watermark and local PostgreSQL viewer are readback.",external)
    add("W08-T03",["engineering-SIM","report-rounds-001","matrix-T03-001"],
        "The original source of watermark is replayed with real dbt/ DuckDB, RDL and ReportViewer. 30 watermarks, 60 reports, with a difference of 0 by key. Two other versions of permissions, release, retreat, and 42 sets of repertoires.",
        "Named Fabric,OneLake,Warehouse, hosting SSRS and CI Site Identity and Window,30 Same as watermark original.")
    add("W09-T03",["action-002","transfer-review-001"],
        "A generic number of orders has been authorized to pass through PostgreSQL execution end and independent read-only observers, and repeated requests have only one effect. In addition, the team has transferred the original source to verify the authorization and the ideapointency.","Name plugin, site operation, source authorization, readback, unknown effects and liability for compensation.")
    add("W10-T03",["knowledge-003","matrix-T06-002"],"Eight categories of local consumers have completed their original withdrawal, preservation, release and clean-up.42 New experience candidates have rejected business applications on an ad hoc basis.","Business intellectual role, actual consumer, legal hold and retention of authorization, signing of SLA and real site playback.")
    add("W11-T03","host-001","The two synthetic subjects submit the handover using the local host, and mTLS has verified the recipient and the only durable receipt.","Name platform, model, version, account number, authorization of tools and use of actual platform.")
    add("W11-U04",["U04-003","U04-source-deltas-001","workspace-launch-002","U04-review-caseflows-003"],
        "Nine View Normal Access, U04 Browser/API/CLI, source and hard duty and triple token observation, to complement local source reauthorization, deletion and replacement. Last Access updates the verified M04 engine.",
        "Independent official signature, physical site ownership, operation and acceptance.")
    add("F3-SLICE RUN-F3",["caseflows-review-001","analysis-matrix-review-001","../analysis/matrix-business-001","matrix-T04-003"],
        "The two separate cases were reopened with 42 prescribed steps to recalculate raw monthly employee/date data, double Ed25519, rule quotations and historical boundaries.","Specify real read-only scenes, source owners, independent business recalculations and F3 on-site confirmation of reception.")
    add("W12-T05 W12-T06","caseflows-review-001","In both cases, 27 independent evidence was verified. CASE-01 was signed in both originals, and CASE-02 was independently verified by the rules for validity and date.","Real pilot identification and independent operational confirmation.")
    add("W12-T07",["engineering-SIM","matrix-T03-001"],"The CASE-03 model and the report are re-opened on a case-by-case basis to compare the value of the independent key.","Formal system of acceptance standards and site-named results.")
    add("W12-T08","matrix-T04-003","CASE-04 42 U05 General request, two actual options, M09 numeric verification, no authority to adjust.","Real resource constraints, posts and signatures.")
    add("W12-T09",["action-002","transfer-review-001","../team-transfer"],"CASE-05 Local numbers and work order conversions are readback effects.","Name business plugin and formal confirmation receipt.")
    add("W12-T10",["matrix-T06-002","knowledge-003"],"CASE-06 Synthetic feedback candidate and withdrawal control.","Responsible for the source of knowledge and officially recognized receipt.")
    add("W13-T03",["pg-restore","deploy-002","capacity","graph"],
        "Prototype PostgreSQL 16.16 Double Cluster Restoration; four logical deployment templates; 27 map load units and 108 capacity observation periods.",
        "Independent area, KMS, geographic strategy, cost, officially signed load and actual RPO/RTO testing.")
    add("W13-T04 W13-T05 F5-D-LOCAL F5-D-PRIVATE F5-D-PUBLIC F5-D-HYBRID",["F5-handoff-001","pg-restore","deploy-002"],
        "Four configurations transfer compressed packages, members digest, dependent/SBOM/NOTICE, candidates for SLO, initial/upgrade/reverse versions per configuration. 64 reruns are passed after depressure.",
        "Target sites and mirrors, independent on-site review, disposal of loopholes, costs and disaster preparedness, duty and compensation liability, on-site operating windows, issuance of approvals.")
    all_nodes={n["id"] for n in read(DAG)["nodes"]}
    assert set(topics)<=all_nodes
    files={p.relative_to(root).as_posix():digest(p) for p in sorted(root.rglob("*")) if p.is_file() and p!=root/"manifest.json"}
    replays={str(p.relative_to(ROOT).as_posix()):digest(p) for d in ["integrations/20261130/system-integration","integrations/20261130/context-inspector",
                "src/eaief/ui/view_4"] for p in sorted((ROOT/d).glob("*.py"))}
    for f in ["ops/open_workspace.ps1","ops/open_workspace.py","tests/ui/context_inspector.py","tests/ui/context_inspector_browser.py",
              "tests/ui/context_inspector_deltas.py","tests/ui/isolated_workspace_launcher.py","tests/ui/review_context_inspector.py"]:
        replays[f]=digest(ROOT/f)
    for name in ("T03-001","T04-003","T06-002"):
        rows=read(root/("matrix-"+name)/"manifest.json")["rows"]
        assert len(rows)==42==len({(r["variant"],r["seed"]) for r in rows}) and all(len(r["drafts"])==2 for r in rows)
    counts={}
    for label in ("host-001","action-002","knowledge-003","deploy-002","engineering-SIM","U04-003","F5-handoff-001/replayed"):
        checks=read(root/label/"checks.json");assert all(c["passed"] for c in checks)
        counts[label]=len(checks)
    graph=read(root/"graph/cells.json")
    capacity=read(root/"capacity/checks.json")
    assert all(x["incorrect"]==0 and x["effect_mismatches"]==0 for x in capacity["states"])
    summary=dict(checks=counts,sources=54,case01_02_review_checks=sum(len(x["checks"]) for x in read(root/"caseflows-review-001/review.json").values()),
                 distinct_source_watermarks=read(root/"report-rounds-001/manifest.json")["distinct_source_watermarks"],graph_cells=len(graph),
                 graph_requests=sum(r["samples"] for r in graph),capacity_cells=len(read(root/"capacity/scale.json")),
                 capacity_requests=len(gzip.open(root/"capacity/requests.jsonl.gz").read().splitlines()),matrix_business_cells=126,
                 deployment_pack="F5-handoff-001/EAIEF-four-profiles-SIM.zip")
    subject_paths={"CASE-01":"../analysis/matrix-business-001/manifest.json","CASE-02":"../analysis/matrix-business-001/manifest.json",
                   "CASE-03":"matrix-T03-001/manifest.json","CASE-04":"matrix-T04-003/manifest.json",
                   "CASE-05":"../team-transfer/manifest.json","CASE-06":"matrix-T06-002/manifest.json"}
    case_subjects={k:dict(primary=f,sha256=digest(root/f)) for k,f in subject_paths.items()}
    independent_matrices={n:digest(root/"engineering-matrix-review-caseflows-001"/(n+".json")) for n in ["T03","T04","T06"]}
    content=dict(scope="Isolated Project Actual Tests and Pre-trial Materials. Official authorization and on-site signature are formally ledger records.",created_utc=datetime.now(timezone.utc).isoformat(),
                 dag_sha256=digest(DAG),tasks=topics,six_case_business_sources=case_subjects,independent_matrix_review=independent_matrices,summary=summary,implementation_sha256=replays,evidence_sha256=files)
    (root/"manifest.json").write_text(json.dumps(content,ensure_ascii=False,indent=2),"utf8")
    print(len(topics),len(files),summary)

if __name__=="__main__":build(Path(sys.argv[1]).resolve())
