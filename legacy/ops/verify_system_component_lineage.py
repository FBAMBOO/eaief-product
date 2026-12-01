"""Boundary-specific equivalence of original direct observations across fully inventoried installed packages."""
import ast
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_installed import ROOT,OUT,read,ref,checked,inventory,save
from verify_system_reuse import canonical

COMMON={
"joint-018":"the loopback model, hard-atom context builder and typed quantity reader",
"release-cases-018":"the analysis-cases CLI, CASE-01 and CASE-02 scenario runner and rule planner, protected output signer and SQLite trace reader",
"gate-cases-018":"the isolated stage and context gate, discovery budget and receivers",
"corrected-05-018":"the native stage/profile evaluator and persistent test observer",
"original-case-05-018":"the staged query, cycle, withdrawal and downstream evidence callbacks",
"knowledge-cases-018":"knowledge revision, external state-machine guards, invalidation and cold restore",
"finding-F07-018":"the seven native knowledge revocation and recovery transitions",
"orders-018-orders":"source-backed order, authorizer, atomic delivery and source receipt",
"orders-018-recovery":"idempotent order delivery, restore, fences and independent receiver",
"ac10-system-018":"engineering report planner, release authority, native dbt compile and ReportViewer render",
"ac14-system-018":"MCP, SDK and independent sidecar with brokered source decisions",
"platform-018-CHECK-P02":"the registered narrow source-identity API and revocation observer",
"platform-018-W08-T03":"local engineering artifact and renderer compatibility probes",
"platform-018-W11-T03":"the native host and model probe and independent receiver",
"keyed-bound-metadata-018":"the versioned metadata readback of the synthetic authenticated source",
"keyed-bound-trace-018":"the protected SQLite trace reader for an already published output",
"gate-findings-018-gate":"the profile/template and explicit three-valued conditional evaluator",
"gate-findings-018-phase":"the independently observed stage, native model budget, role and control paths",
}
RELATIONS={
"ac04-system-018":"temporal endpoint provenance, authenticated registry views, TTL and withdrawal",
"acceptance-018-AC01":"analysis-workspace numeric analysis and ontology boundary",
"acceptance-018-AC09":"analysis-workspace matched-grain business analysis",
"corrected-03-018":"the native conflict evaluator for heterogeneous aggregation definitions",
"original-case-03-018":"the relation evaluator with source versions, units and accepted mappings",
"keyed-bound-catalog-018":"the ordinary relation evaluator at the selected visibility and time",
"temporal-replay-018":"catalog evidence version eligibility and snapshot rows",
"temporal-reorder-018":"two physical data-source arrival sequences and time-aware relation selection",
"evidence-roots-018":"multi-hop evidence ancestry and independent-root counts",
}

def pins(value):
    if isinstance(value,dict):
        if isinstance(value.get("path"),str) and isinstance(value.get("sha256"),str):yield value
        else:
            for child in value.values():yield from pins(child)
    if isinstance(value,list):
        for child in value:yield from pins(child)

def verify(release):
    assert release in ("019","020")
    inst=ref(OUT/("installed-reference-"+release+".json"));cert=read(checked(inst));target=cert["candidate"]
    subject={};members={};order=["016","018","019"]+(["020"] if release=="020" else [])
    for label in order:
        suffix="" if label=="016" else "-"+label
        receipt=read(OUT/("installed-reference"+suffix+".json"))
        subject[label]=receipt["candidate"];members[label],_=inventory(subject[label])
    assert cert["parent"]==subject[order[-2]] and target==subject[release]
    plans={};external={};nodes={};dates={};group=dict(COMMON)
    if release=="019":group.update(RELATIONS)
    else:group["scoring-risk-019"]="the native M15 ledger report, original run rows and six nonzero event-count trials after remediation"
    baseline=read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")
    graph={n["id"]:n for n in baseline["nodes"]}
    envelope={label:read(OUT.parent/("release-"+label)/"result.json") for label in order[2:]}
    assert envelope["019"]["source_diff"]["changed_callable"]==["RunLedger.report"]
    if release=="020":assert set(envelope["020"]["source_diff"]["affected"])=={"Relations._verified_root","Relations.evaluate"}
    # Count direct publication dependencies independently in each source archive. The isolated
    # CASE-01/02 loads analysis-cases/run.py; the analysis-workspace API is a separate route.
    with ZipFile(checked(subject["018"])) as pack:
        imports={}
        for member in pack.namelist():
            if not member.endswith(".py"):continue
            for node in ast.walk(ast.parse(pack.read(member).decode("utf-8-sig"))):
                if isinstance(node,ast.ImportFrom) and node.module in ("eaief.observability","eaief.relations"):
                    imports.setdefault(node.module,set()).add(member)
        assert imports["eaief.observability"]=={"src/eaief/ui/view_9/__init__.py","tests/ui/review_ops_fixture.py"}
        assert imports["eaief.relations"]=={"integrations/20261130/analysis-workspace/analysis.py","tests/ui/information_fixture.py"}
        for src in (m for m in pack.namelist() if m.startswith("integrations/20261130/analysis-cases/") and m.endswith(".py")):
            assert b"from analysis import" not in pack.read(src) and b"analysis-workspace" not in pack.read(src)
        for src in (m for m in pack.namelist() if m.endswith(".zip")):
            with ZipFile(io.BytesIO(pack.read(src))) as inner:
                assert all(not any(name in inner.read(m) for name in (b"eaief.observability",b"eaief.relations")) for m in inner.namelist() if m.endswith(".py"))
    def closure(source):
        chain=order[order.index(source):]
        return {k:v for k,v in members[source].items() if all(members[b].get(k)==v for b in chain)}
    def plan(link):
        checked(link);plans[link["path"]]=link
        for asset in pins(read(checked(link))):
            path=asset["path"]
            if path.startswith(("ops/","tests/","adapters/",".runtime/verified/","baseline-revisions/")):
                checked(asset);external[path]=asset["sha256"]
    for name,scope in group.items():
        link=ref(OUT/(name+".json"));report=read(checked(link));binding=report["run_binding"];source=next(k for k,v in subject.items() if v==binding["candidate"])
        assert source!=release
        components=closure(source);assert len(components)>=201
        root_scope=" Independently rehashed the complete unchanged component superset and all named fixed external inputs. The original ordinary entry point does not invoke the changed score/UI launcher"+(" or transitive relation evaluator." if release=="020" and source=="018" else ".")
        plan(report["registration"])
        for fixed in (binding["runner"],binding["dataset"],report["recalculator"]):
            checked(fixed);external[fixed["path"]]=fixed["sha256"]
        for node_id,item in report["nodes"].items():
            status=item["status"];stamp=(status in ("PASS","FAIL"),binding["ended_at"],name)
            if node_id in dates and dates[node_id]>=stamp:continue
            m=dict(review=link,source_candidate=subject[source],status=status,components=components,finding="Original observation of "+scope+" retains its own version, measured coverage, decision and window."+root_scope)
            if status=="PASS":assert canonical(graph[node_id])==item["criterion_sha256"];m["criterion_sha256"]=item["criterion_sha256"]
            nodes[node_id]=m;dates[node_id]=stamp
    inherited=read(OUT/"equivalence-018.json")
    for link in inherited["original_plans"]:plan(link)
    for path,sha in inherited["external_pins"].items():checked(dict(path=path,sha256=sha));external[path]=sha
    for node,item in inherited["nodes"].items():
        if node in nodes:continue
        for k,v in item["components"].items():assert all(members[b][k]==v for b in order)
        original=read(checked(item["review"]));assert original["run_binding"]["candidate"]==subject["016"]
        nodes[node]=dict(item,source_candidate=subject["016"],status="PASS")
    return save("equivalence-"+release,dict(revision="CR-F2-005",baseline=cert["baseline"],candidate=target,parent=cert["parent"],recalculator=ref(Path(__file__).resolve()),installation=inst,nodes=nodes,
        original_plans=list(plans.values()),external_pins=external,
        excluded_affected=list(RELATIONS) if release=="020" else [],scope="Only the named directly exercised operations. Native candidate, original report digest, predicate and timestamp stay attached. The changed M15/UI path, current launch acceptance, and any unproven execution closure require direct measurement."))
if __name__=="__main__":print(verify(sys.argv[1]))
