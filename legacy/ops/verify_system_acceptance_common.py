"""Create bounded case, card and acceptance findings from separate independently evaluated conditions."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,ref,checked,canonical,save
from reference_dispatch import requirements

def classify(reports, graph, node_id, status, message, evidence):
    node=graph[node_id];data=dict(status=status,criteria={"independent_finding":message})
    if status=="PASS":
        data["criterion_sha256"]=canonical(node)
        req={}
        for rule in requirements(node):
            label=rule
            if rule.startswith("evidence_gate/"):
                label=node["detail"]["evidence_gate"][int(rule.split("/")[1])]
            req[rule]=dict(status="PASS",finding=f"{label}: {message}",evidence=evidence)
        data["requirements"]=req
    reports[node_id]=data

def submit(group,file,results,raw,comparators=None):
    folder=OUT.parent/"acceptance"/group/"run-001"
    reg,end=ref(folder/"registration.json"),ref(folder/"end.json")
    p,r=read(checked(reg)),read(checked(end))
    assert r["exit_code"]==0 and r["registration"]==reg and p["registered_at"]<=r["started_at"]<=r["ended_at"]<=p["until"]
    assert p["candidate"]==read(OUT/"installed-reference.json")["candidate"]
    links=p["assets"]; checks=links.values() if isinstance(links,dict) else links
    for item in checks:checked(item)
    for item in r["raw"]:checked(item)
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for num, (cases, acceptance) in results.items():
        for suffix,(state,text,support) in cases.items():
            classify(nodes,graph,"SYS-T-AC"+num+"-"+suffix,state,text,support)
        status="PASS" if len(cases)==3 and all(f[0]=="PASS" for f in cases.values()) and acceptance[0]=="PASS" else "PARTIAL"
        for key in ("W12-A"+num,"SIGN-AC"+num):
            classify(nodes,graph,key,status,acceptance[1],acceptance[2])
    return save("acceptance-016-r2-"+group,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(file),nodes=nodes,run_binding=dict(candidate=p["candidate"],dataset=p.get("gold",p["cards"]),runner=p["runner"],
        raw=r["raw"]+raw+[ref(Path(__file__).resolve())]+(comparators or []),registered_at=p["registered_at"],started_at=r["started_at"],ended_at=r["ended_at"],window_sources=[reg,end],
        isolation=p["isolation"],data_origin="SYNTHETIC")))
