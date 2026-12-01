"""Drive registered F11 plans against two physical engines, independent daily SQL and M09."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/validation"),str(ROOT/"tests/planning")]
from adapters.analytics import LocalSource,METRIC,SemanticQueries
from capability_fixture import planning_fixture
from validation_fixture import validation_fixture


def seal(node,out,inputs,components,checks,description,command):
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    read=lambda p:json.loads(p.read_bytes())
    pin=lambda p:sha256(p.read_bytes()).hexdigest()
    ptr=read(dispatch/"current.json")
    records=read(dispatch/ptr["registry"]["path"])["records"]
    ready=read(dispatch/ptr["dispatch"]["path"])["ready"]
    if node not in ready and records.get(node,{}).get("status")!="ACCEPTED":
        raise ValueError("Object not admitted")
    (out/"checks.json").write_text(json.dumps(checks,indent=2,ensure_ascii=False),encoding="utf8")
    if not checks or any(not r["passed"] for r in checks):
        raise AssertionError([r for r in checks if not r["passed"]])
    card=next(n for n in read(inputs/"plan/dispatch/dag.json")["nodes"] if n["id"]==node)
    subject=dict(node_id=node,producer_id="Codex /root",measured_at=datetime.now(timezone.utc).isoformat(),
        scope=description,command=command,assertions=len(checks),upstream_subjects={k:records[k]["subject_sha256"] for k in card["deps"]},
        inputs={k:pin(inputs/k) for k in card["detail"]["inputs"]},
        components={k:pin(ROOT/k) for k in components},evidence={p.relative_to(out).as_posix():pin(p) for p in sorted(out.rglob("*")) if p.is_file()})
    (out/"manifest.json").write_text(json.dumps(subject,ensure_ascii=False,indent=2),encoding="utf8")
    print(node,len(checks),pin(out/"manifest.json"))


def run(inputs,pg,native,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,actual,want):
        checks.append(dict(case=case,actual=actual,expected=want,passed=actual==want))
    def revisions(env):
        revision=1
        def revise(parameters,**extra):
            nonlocal revision
            revision+=1
            profile=dict(env["profile"],query_parameters=parameters,**extra)
            context=env["update"]("plan-profile",profile,revision=revision)
            return env["planner"].propose(context,"query",parameters)
        return revise
    for dialect in ("sqlite","duckdb"):
        sources=out/dialect/"sources"
        subprocess.run([native,"-I","-B",str(ROOT/"tests/analytics/source_cases.py"),inputs,sources,dialect],check=True)
        gold=json.loads((sources/"oracle.json").read_bytes())
        params=dict(METRIC,cutoff=20,role="sim-a-reader",watermark=gold["clean"]["watermark"])
        task="query-"+dialect
        with planning_fixture(inputs,pg,out/dialect/"plan",task=task,dialect=dialect,query_parameters=params) as env:
            revise=revisions(env)
            def source_for(name,**overrides):
                binding=dict(tenant="site_east",actor="analyst",source_role="sim-a-reader",domain="isolated/"+task,
                             dialect=dialect,database=sources/(name+".db"),watermark=gold[name]["watermark"])
                return LocalSource(**(binding|overrides))
            observed={}
            for name,oracle in gold.items():
                source=source_for(name)
                args=dict(params,watermark=source.watermark)
                packet=revise(args)
                adapter=SemanticQueries(env["planner"],inputs,native,[source])
                physical=sha256(source.database.read_bytes()).hexdigest()
                result=adapter.execute(packet["reference"])
                observed[name]=result
                valid=name in ("clean","late","relabeled","valid_scd")
                check(dialect+"/"+name+" status",result["status"],"ok" if valid else "gap")
                check(dialect+"/"+name+" actual business query count",result["executed"],int(valid))
                check(dialect+"/"+name+" file byte changes",sha256(source.database.read_bytes()).hexdigest()!=physical,False)
                if valid:
                    check(dialect+"/"+name+" source-key oracle",result["rows"],oracle["rows"])
                    check(dialect+"/"+name+" watermark and version",[result["watermark"],result["test_version"]],[source.watermark,params["test_version"]])
                    check(dialect+"/"+name+" plan and SQL pins",[result["plan_digest"]==packet["digest"],len(result["sql_sha256"])],[True,64])
                else:
                    check(dialect+"/"+name+" precise gap",result.get("reason"),dict(null="invalid_fact",missing="grain_mismatch",
                        duplicate="duplicate_source_key",scd="temporal_mapping",zero="zero_denominator")[name])
                if name=="clean":
                    with validation_fixture(inputs,pg,out/dialect/"validation",planning=(env,packet)) as val:
                        subject,*_=val["register"]("queried-"+dialect,gold=oracle["rows"],artifact_rows=result["rows"],readback_rows=oracle["rows"])
                        check(dialect+"/independent signed readback",val["validator"].evaluate(subject)["validation"]["status"],"pass")
            assert sum(r[2] for r in gold["clean"]["rows"])==sum(r[2] for r in gold["relabeled"]["rows"])
            check(dialect+"/equal total changed actual group",observed["clean"]["rows"]!=observed["relabeled"]["rows"],True)
            (out/dialect/"queries.json").write_text(json.dumps(observed,indent=2),encoding="utf8")
        # Negative variants have their own source history, all inside the granted bitemporal cutoff.
        with planning_fixture(inputs,pg,out/dialect/"negative-plan",task=task,dialect=dialect,query_parameters=params) as env:
            revise=revisions(env)
            profile=env["profile"]
            source=source_for("clean")
            packet=revise(params)
            for key,value in (("actor","other"),("tenant","elsewhere"),("source_role","sim-a-validator"),("domain","other-domain"),
                              ("watermark","1"*64),("database",sources/"late.db")):
                port=SemanticQueries(env["planner"],inputs,native,[source_for("clean",**{key:value})])
                denied=port.execute(packet["reference"])
                check(dialect+"/binding "+key,(denied["status"],denied["executed"]),("gap",0))
            adapter=SemanticQueries(env["planner"],inputs,native,[source])
            for field in ("unit","months","denominator","calendar","dimension_matches","metric","watermark","test_version"):
                partial=dict(params)
                del partial[field]
                invalid=revise(partial)
                result=adapter.execute(invalid["reference"])
                check(dialect+"/absent "+field,(result["status"],result["executed"]),("gap",0))
            for field,value in (("source","unknown-view"),("role","admin"),("dimension_matches",True),("cutoff",28)):
                invalid=revise(dict(params,**{field:value}))
                result=adapter.execute(invalid["reference"])
                check(dialect+"/wrong "+field,(result["status"],result["executed"]),("gap",0))
            bad=revise(params,asset_refs=[dict(profile["asset_refs"][0],id="unlisted")])
            check(dialect+"/unknown asset",adapter.execute(bad["reference"])["executed"],0)
            limited=revise(params,max_rows=1)
            res=adapter.execute(limited["reference"])
            check(dialect+"/row limit suppresses values",[res["status"],res["executed"],res["rows"]],["gap",1,[]])
            try:adapter.execute(packet["reference"])
            except (PermissionError,ValueError):denied=True
            else:denied=False
            check(dialect+"/superseded plan",denied,True)
    seal("W08-T01",out,inputs,["adapters/analytics/__init__.py","adapters/analytics/native.py","tests/analytics/source_cases.py",
        "tests/analytics/product.py","tests/planning/capability_fixture.py","src/eaief/planning/__init__.py","src/eaief/validation/__init__.py"],
        checks,"Registered read-only SIM query plans on SQLite and DuckDB, source-key reconciliation and independent signed M09 readback.",
        "service/python -I -B tests/analytics/product.py <verified> <pg-bin> <query-python> <fresh-directory>")


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
