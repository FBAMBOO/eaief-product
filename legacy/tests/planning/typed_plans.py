"""Exercise the M07 draft port with live role grants, source descriptors and the local W02/W03 services."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime,timezone
import gc
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(Path(__file__).parent),str(ROOT/"src")]
from capability_fixture import planning_fixture,encoded,pin
from eaief.approval import withdraw
from eaief.planning import CAPS


def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2)+"\n","utf8")


def sign(env,proposal):
    request=dict(operation=proposal["digest"],tenant="site_east",subject="requester",target="source-one",environment="isolated-sim",
                 revision=1,epoch=4,purpose="bounded-test",effect="append-marker",params=proposal["plan"]["parameters"])
    now=int(time())
    approval=dict(request=pin(request),expires=now+600,**{"from":now-5},signer="approver",subject="requester",delegate="executor",max_quantity=5)
    messages=(request,approval,{"request":pin(request),"approval":pin(approval)})
    sig={r:env["approval_keys"][r].sign(encoded(m)) for r,m in zip(("requester","approver","executor"),messages)}
    return request,approval,sig


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    results=[]
    def check(name,v,w):
        results.append(dict(test=name,observed=v,expected=w,passed=v==w))
        if v!=w:
            save(out/"failure.json",results[-1])
            raise AssertionError(results[-1])
    def deny(name,f):
        try:f()
        except (ValueError,PermissionError):v="denied"
        else:v="allowed"
        check(name,v,"denied")
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        with planning_fixture(inputs,pg,Path(tmp)/"primary") as env:
            port,ref=env["planner"],env["context_ref"]
            p=env["params"]
            proposals={k:port.propose(ref,k,args) for k,args in p.items()}
            save(out/"proposals.json",proposals)
            for i,(kind,result) in enumerate(proposals.items(),2):
                check(kind+" exact capability order",result["order"],list(CAPS[:i]))
                check(kind+" actor and task",result["plan"]["task_id"],env["task"])
                check(kind+" source-readable current plan",port.reopen(result["reference"]),result)
                check(kind+" exact rerun stable",port.propose(ref,kind,p[kind]),result)
                for key in result["order"]:
                    proof=result["capabilities"][key]["evidence_ref"]
                    observed=env["authority"]["observer"].execute("SELECT attested,authorized,locator FROM eaief_catalog.source_evidence WHERE source_digest=%s",(proof["id"],)).fetchone()
                    check(kind+" independent native witness "+key,list(observed),[True,True,"local-evidence/"+proof["id"]])
            query=proposals["query"]
            check("query typed source cutoff",query["plan"]["parameter_values"]["cutoff"],20)
            check("complete engineering outputs",proposals["engineering"]["plan"]["artifact_kinds"],["dbt","report","pipeline","tests"])
            action=proposals["action"]
            signed=sign(env,action)
            check("three isolated source signatures current",port.approval_matches(action["reference"],*signed),True)
            check("missing third signature",port.approval_matches(action["reference"],signed[0],signed[1],{"requester":signed[2]["requester"]}),False)
            changed=port.propose(ref,"action",{"quantity":2})
            check("new parameter revision",changed["reference"]["revision"],2)
            check("old signatures on changed quantity",port.approval_matches(changed["reference"],*signed),False)
            deny("old plan superseded",lambda:port.reopen(action["reference"]))
            returned=port.propose(ref,"action",{"quantity":1})
            check("return-to-old-content new approval binding",returned["digest"]!=action["digest"],True)
            check("no revival of old consent",port.approval_matches(returned["reference"],*signed),False)
            now_signed=sign(env,returned)
            withdraw(env["approval_source"],"site_east","source-one",now_signed[1])
            check("withdrawn project fixture approval",port.approval_matches(returned["reference"],*now_signed),False)
            with closing(sqlite3.connect(env["approval_source"])) as db:
                check("drafting and consent checks cause zero target effects",db.execute("SELECT count(*) FROM approval_effect").fetchone()[0],0)
                check("no approval submitted",db.execute("SELECT count(*) FROM approval_audit").fetchone()[0],0)
            for i,changes in enumerate(({"months":["2026-01","2026-02"]},{"environment":"PROD"},{"watermark":"other"},
                                        {"cutoff":True},{"cutoff":33},{"dimension_matches":True},{"sql":"unregistered"})):
                deny("unsupported typed query "+str(i),lambda changes=changes:port.propose(ref,"query",dict(p["query"],**changes)))
            for kind,params in (("action",{"quantity":True}),("action",{}),("engineering",{"deploy":True}),("other",{})):
                deny("unqualified "+kind+str(params),lambda kind=kind,params=params:port.propose(ref,kind,params))
            for key,value in (("tenant","site_west"),("revision",True),("kind","execution")):
                deny("foreign or invalid plan "+key,lambda:port.reopen(dict(query["reference"],**{key:value})))
            cutoff=port.propose(ref,"query",dict(p["query"],cutoff=10))
            check("changed window typed and registered",cutoff["plan"]["parameter_values"]["cutoff"],10)
            with closing(sqlite3.connect(port.ledger)) as db:
                check("persisted three lineages",db.execute("SELECT count(DISTINCT id) FROM proposals").fetchone()[0],3)
                db.execute("UPDATE proposals SET record=? WHERE id=? AND revision=?",(b"{}",cutoff["reference"]["id"],cutoff["reference"]["revision"]))
                db.commit()
                deny("damaged ledger payload",lambda:port.reopen(cutoff["reference"]))
            quota=env["budget"]
            check("no workflow budget consumed by drafts",quota.inspect()["accounts"],[dict(unit="proposal_nodes",capacity=4,held=0,spent=0)])
            quota.add("other-reservation","authorized isolated task",{"proposal_nodes":3})
            check("W03 resource held",bool(quota.claim("other-reservation",1,"worker",60)),True)
            deny("real W03 local quota no longer available",lambda:port.reopen(proposals["engineering"]["reference"]))
            env["authority"]["grant"](env["task"],2,{"allow":False})
            deny("current origin revocation",lambda:port.propose(ref,"action",{"quantity":1}))
        def mutate(key,fn):
            return lambda documents:fn(documents[key])
        def contract(**delta):return lambda doc:doc["contract"].update(delta)
        cases=[
            ("cycle",mutate("capability-read-source",contract(preconditions=["build"]))),
            ("missing",lambda docs:docs.pop("capability-compare")),
            ("degraded",mutate("capability-compare",lambda d:d.update(status="degraded"))),
            ("false effect",mutate("capability-build",contract(effect="read"))),
            ("unqualified publisher",mutate("capability-build",contract(producer_ref="site_east:M11"))),
            ("foreign skill",mutate("capability-build",contract(auth_scope={"domain":"external"}))),
            ("unavailable dotted input",mutate("capability-build",contract(preconditions=[]))),
            ("timeout zero",mutate("capability-build",contract(timeout_ms=0))),
            ("unknown output",mutate("capability-build",contract(postconditions=["publish"]))),
            ("foreign reference",mutate("plan-profile",lambda d:d.update(repo_ref={**d["repo_ref"],"tenant":"site_west"}))),
            ("unqualified worktree",mutate("plan-profile",lambda d:d.update(allowed_paths=["../other"]))),
        ]
        for index,(name,fn) in enumerate(cases):
            with planning_fixture(inputs,pg,Path(tmp)/str(index),changes=fn) as env:
                deny("current catalog "+name,lambda:env["planner"].propose(env["context_ref"],"engineering",{}))
        with planning_fixture(inputs,pg,Path(tmp)/"drift",dialect="duckdb") as env:
            port,ref=env["planner"],env["context_ref"]
            q=env["params"]["query"]
            old=port.propose(ref,"query",q)
            check("second registered dialect",old["plan"]["dialect"],"duckdb")
            new=deepcopy(env["documents"]["capability-compare"])
            new["contract"]["revision"]=2
            current=env["update"]("capability-compare",new)
            deny("capability revision invalidates old reader",lambda:port.reopen(old["reference"]))
            revised=port.propose(current,"query",q)
            check("new tool version",revised["capabilities"]["compare"]["revision"],2)
            check("new tool and same parameters create new digest",revised["digest"]!=old["digest"],True)
        gc.collect()
    save(out/"checks.json",results)
    node="W07-T02"
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    curr=json.loads((dispatch/"current.json").read_bytes())
    registry=json.loads((dispatch/curr["registry"]["path"]).read_bytes())["records"]
    accepted=registry.get(node,{}).get("status")=="ACCEPTED"
    if not accepted and node not in json.loads((dispatch/curr["dispatch"]["path"]).read_bytes())["ready_product_cards"]:
        raise ValueError("Ineligible")
    card=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    names=["src/eaief/planning/__init__.py","tests/planning/capability_fixture.py","tests/planning/typed_plans.py",
           "src/eaief/approval/__init__.py","src/eaief/budget/__init__.py","src/eaief/context/__init__.py",
           "tests/context/context_fixture.py","experiments/W08/semantic_query.py"]
    summary=dict(node_id=node,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),assertions=len(results),
        components={p:sha(ROOT/p) for p in names},inputs={p:sha(inputs/p) for p in card["detail"]["inputs"]},
        upstream_subjects={k:registry[k]["subject_sha256"] for k in card["deps"]},
        evidence={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()},
        replay="service/python -I -B tests/planning/typed_plans.py .runtime/verified <pg bin> <fresh-dir>",
        scope="Current signed M03/M05 SIM descriptors and trusted profile, three F11 plan shapes, W03 quota and W02 three-party consent matching.",
        limits="No external plugin, enterprise tool credentials, production release or automatic business effect.")
    if accepted:summary.update(purpose="read_only_replay",accepted_subject_sha256=registry[node]["subject_sha256"])
    save(out/"manifest.json",summary)
    print(node,len(results),sha(out/"manifest.json"))


if __name__=="__main__":run(*(Path(f).resolve() for f in sys.argv[1:]))
