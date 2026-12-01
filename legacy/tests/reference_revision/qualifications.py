"""Bind each revised PoC and interface criterion to original measurement indexes and current reference receipts."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
RUN=ROOT/"evidence/reference-revision/20261130"
E1=ROOT/".runtime/verified/E1"
LOCAL=ROOT/"evidence/isolated-development/20261130"
REV=ROOT/"baseline-revisions/CR-F2-004"


def read(path):
    return json.loads(path.read_bytes())


def ref(path):
    return dict(path=path.relative_to(ROOT).as_posix(),sha256=sha256(path.read_bytes()).hexdigest())


def survey(out):
    nodes={n["id"]:n for n in read(REV/"dispatch/dag.json")["nodes"]}
    q=RUN/"qualification-001"
    catalog=LOCAL/"regressions/catalog-epoch/checks.json"
    source=ROOT/"evidence/synthetic-acceptance/20261130/source-http-003/manifest.json"
    knowledge=LOCAL/"integration/knowledge-003/checks.json"
    cap=LOCAL/"integration/capacity/manifest.json"
    ops=LOCAL/"integration/F5-independent-restart-001/readback.json"
    host=LOCAL/"integration/host-001/checks.json"
    action=LOCAL/"integration/action-002/checks.json"
    report=LOCAL/"integration/report-rounds-001/manifest.json"
    subscriptions=RUN/"report-lifecycle-independent-002/review.json"
    holdout=ROOT/"evidence/W12-H01/synthetic-20261130-002/score.json"
    pocs={
        1:([RUN/"p01-compat/registration-review.json"],"All five technical criteria tested on the three versioned consumer profiles.",{}),
        2:([q/"propagation.json",E1/"labs/service/evidence/P02/minimal/metrics.json",source],
           "Frozen 534 policy requests, 306/306 required denials recorded, zero forbidden effects or sends, four prior disclosures. 30 reference commits: independent reader withdrawal p95=14.0606ms.",
           {1:"Need qualification for the exact reference IdP, each claimed endpoint and permission grid; the full product grid is wider than this source/reader."}),
        3:([q/"propagation.json",catalog,source,E1/"labs/information/evidence/P03/metrics.json"],
           "Synthetic authoritative key matching P/R 1/1; name-only method has two false positives. Scoped source and cache withdrawal observed. 30 measured source commits.",
           {2:"Match the independently approved reference stewards and sealed business gold to the complete required source qualification."}),
        4:([RUN/"p04-recomputed.json",ROOT/"evidence/W05-T03/independent-root-seal-001/commitment.json",
            ROOT/"evidence/CHECK-P04/independent-root-001/review.json"],
           "384 separately presealed synthetic tasks across 48 families; final 1,152/1,152 expected obligations. Rules, oracle, bounded termination and independent recall rechecked.",{}),
        5:([ROOT/"evidence/W06-T01/independent-platform-001/review.json",ROOT/"evidence/W06-T01/attempt-001/paired-intervals.json",
            ROOT/"evidence/W06-T01/attempt-001/reference/panel5/run.json",ROOT/".runtime/verified/E3/p05/ids-v8-final/summary.json"],
           "2,208 signed reference rows, independent 288 blind SQL cases; zero ranking discrepancies/false returns, 1k/100k/1M, family P95<=20.723ms in independent replay. Paired intervals and build costs recorded.",
           {3:"Qualify approved representative workload/scale for claimed Q target. Samples are tied to named v8 slot/namespace and VM.",
            4:"Resource build times and paired lexical performance exist. Approved Q04 tariffs and cost ceiling still require review."}),
        6:([q/"q06-recomputation.json",ROOT/"evidence/W06-T03/attempt-005/manifest.json",holdout],
           "864 recorded predictions across six separately reported panels; 144 refusals verified. Raw request and native receiver token/contribution checks, exact hard overrun accounting and bootstrap rescore.",
           {5:"Independent qualified business raters plus prior acceptance of the -5pp/15% and cost assumptions are needed for formal Q06."}),
        7:([ROOT/"evidence/W03-T03/attempt-001/frozen-pairs/matched/metrics.json",ROOT/"evidence/W03-T03/independent-platform-001/review.json",
            LOCAL/"integration/pg-restore/results.json",ops],
           "240 paired independent restart trials, 480 killed processes, local DB/Temporal kill-to-verified p95 116.97/1,152.69ms. Semantics bounded to measured recovery domain.",
           {4:"Establish match of W13-T03 authority and exact declared fault domains; candidate local recovery thresholds met."}),
        8:([report,RUN/"pilot-independent-review-003/review.json",LOCAL/"owner-local-cases-review-001/review.json",subscriptions,RUN/"report-lifecycle-002/summary.json",RUN/"subscription-crash-001/readback.json"],
           "On candidate 004, 30 distinct corrections, 15 late inserts, 12 deletes and 30 superseded mirror views held. Independent receiver verified 66 delivered workbooks after 30 native publish/rollback rounds.",
           {4:"Q04/Q09 approval of the corresponding deployment-bound delay or wait/snapshot profile required."}),
        9:([action,LOCAL/"owner-local-cases-review-001/review.json"],
           "Registered conditional signed actions were independently read back from the isolated effect source, with source atomicity/unknown and compensation controls.",{}),
        10:([knowledge,LOCAL/"integration/knowledge-003/observations.json",E1/"labs/information/evidence/P10/metrics.json"],
            "Eight consumers across 30 frozen trials, 240 stale cache-only exposures rejected; direct and approved reuse both 64/64 with 128 vs 96 queries respectively. Current native per-consumer acknowledgements.",
            {5:"Measure/attest P95 for all named current reference consumers, including any newly scoped external queue, under an approved SLA."}),
        11:([host,LOCAL/"integration/F5-independent-restart-001/readback.json"],
            "Role-scoped native handoff, endpoint receiver, project evidence of unsupported handling, checkpoint and local mode probes. External C3 remains closed.",
            {1:"Inventory must bind each declared model/host version and written rights to the corresponding actual probe; independent reference models may only support their listed modes."}),
        12:([holdout,LOCAL/"matrix/independent-readback.json",ROOT/"evidence/W12-H01/dual-rating-20261130-001/raw.json"],
            "Original 18-AC, routing and observations are independently indexed. Holdout stats are scoped. Rater-control machinery is demonstrated.",
            {1:"Full 18-AC predicate results and independent risk evaluation on the final single candidate still required.",
             2:"New candidate's complete deterministic and subjective matrix required for formal per-treatment inference.",
             3:"Prior business noninferiority margin/weights plus independently attributable double rating and arbitration are outstanding."}),
        13:([report,subscriptions,LOCAL/"integration/engineering-SIM/manifest.json",LOCAL/"owner-local-cases-review-001/review.json"],
            "Real dbt/ReportViewer and local source, CI approval, rollback and subscriber receipts are scoped to the identified reference destination.",
            {1:"Hosted SSRS subscriptions and Fabric-specific advertised features require the actual named product; target vendor claims remain explicitly unqualified."}),
        14:([cap,ops,LOCAL/"integration/pg-restore/results.json"],
            "Observed capacity, signed-restart and recovery on identified local process and database boundaries. Measured results apply per test profile.",
            {1:"Validate the final complete product on its signed workload and full required security scope.",2:"Match all lanes to the common approved topology, budget and recovery journal.",
             3:"Approve workload/duration, fault boundaries, costs and ceilings before full-product capacity acceptance.",4:"Governance acceptance of Q04 profile is outstanding.",
             6:"Four isolated deployment profiles are documented/witnessed locally; each promised topology must have declared fault and cost boundaries."})
    }
    interfaces={
        "IDENTITY":([source,catalog,LOCAL/"owner-direction-001/index.json"],"Current approved role/window for the exact reference IdP, sources and exits, independent deny audit, prior legal disclosures and complete endpoint grid."),
        "SOURCE":([source,catalog,RUN/"pilot-independent-review-003/review.json"],"Name authorised steward and two independent pre-run domain experts for the complete claim-specific gold corpus, scope and acceptance."),
        "MODEL":([host,q/"q06-recomputation.json"],"Bind exact public or synthetic model bytes, software rights, independently approved business margins; external PEP unqualified for C3."),
        "ACTION":([action,LOCAL/"owner-local-cases-review-001/review.json"],"Bound object/account and current limited action window; match independent before/after readings and separate compensation grant on this reference version."),
        "REPORT":([report,subscriptions,LOCAL/"owner-local-cases-review-001/review.json"],"Candidate 004 meets named local 30-round reference trace and subscriptions. Q09 acceptance requires applicable preapproved lag/unknown threshold and qualification of each specifically promised Fabric/SSRS implementation."),
        "KNOWLEDGE":([knowledge,LOCAL/"integration/knowledge-003/observations.json"],"Approve distinct lifecycle roles and retention/cleanup deadline and demonstrate independent consumer P95/timeout for this exact topology."),
        "OPERATIONS":([cap,ops,LOCAL/"integration/pg-restore/results.json"],"Freeze target workload/rates, budget, accepted restoration fault boundaries, KMS and current observer/owner before commercial capacity claims."),
        "EVALUATION":([holdout,q/"q06-recomputation.json",ROOT/"evidence/W12-H01/dual-rating-20261130-001/raw.json"],"Two prequalified independent domain raters and arbiter, sealed answers, signed margin/cost and complete observed run matrix."),
    }
    result={}
    for i,(files,findings,open_items) in pocs.items():
        code=f"P{i:02}"; key="CHECK-"+code
        idx=E1/"poc"/code/"metrics.json"
        for item in read(idx)["measured"]:
            raw=(E1/item["path"]).read_bytes()
            assert len(raw)==item["bytes"] and sha256(raw).hexdigest()==item["sha256"]
        criteria=nodes[key]["detail"]["criteria"]
        result[key]=dict(dependencies=nodes[key]["deps"],evidence=[ref(p) for p in [idx,*files]],measured=findings,
            criteria=[dict(id=c["id"],criterion=c["criterion"],status="PARTIAL" if k in open_items else "COVERED_IN_TESTED_SCOPE",
                           remaining=open_items.get(k)) for k,c in enumerate(criteria,1)],scope="synthetic or permitted source, identified program versions")
    iface={}
    for name,(files,need) in interfaces.items():
        stages={}
        for stage in ("ENTRY","TRIAL","QUAL"):
            key=stage+"-I-"+name
            n=nodes[key]
            stages[key]=dict(dependencies=n["deps"],role=n["role"],acceptance=n["detail"].get("acceptance"),
                             applicable_thresholds=n["detail"].get("evidence_thresholds"))
        iface[name]=dict(stages=stages,evidence=[ref(p) for p in files],remaining=need)
    assert len(result)==14 and sum(len(x["criteria"]) for x in result.values())==68 and len(iface)==8
    out.mkdir(parents=True,exist_ok=False)
    data=dict(baseline=ref(REV/"manifest.json"),at=datetime.now(timezone.utc).isoformat(),producer="Codex /root/reftrial",
              scope="Preassessment and evidence inventory; actual formal status is computed by dependency-aware dispatcher.",
              pocs=result,interfaces=iface)
    (out/"nodes.json").write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf8")


if __name__=="__main__":
    survey(Path(sys.argv[1]).resolve())
