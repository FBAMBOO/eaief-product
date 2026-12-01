"""Rebuild and exercise the combined 016 candidate, using intact predecessor inputs and oracles."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
import system_evaluation_register as prior
from system_evaluation_register import study

OUT=ROOT/"evidence/system-revision/005/release-016"
PKG=OUT/"candidate/EAIEF-REF.zip"
CHECK=OUT/"quantity"
FILES=("ops/deploy/manager.py","src/eaief/context/__init__.py","src/eaief/context/quantity.py")
CASES=("ordinary","scoped_field","unsupported","gate_revocation","grant_revocation","source_changed","cross_tenant","during_read")


def protocol():
    return dict(revision="CR-F2-005",candidate=study.ref(PKG),previous=study.ref(study.PACKAGE),
                fields=study.read(prior.OUT/"protocol.json")["fields"],
                driver=study.ref(Path(__file__).resolve()),fixed_gold=study.ref(prior.OUT/"answers.json"),
                panel=study.ref(prior.OUT/"questions.json"),regression="48 prior known cases × 3 paths and 15 refusal controls; release compatibility replay.",
                authority_cases=list(CASES),required="Exact field, unit, source and witness, monotonically bound current context. Reject unsupported fields, source changes, revoked grant and gate, foreign context and a policy that changes during the call. No model request.",
                baseline=study.ref(ROOT/"baseline-revisions/CR-F2-005/manifest.json"))


def live_checks(home,work):
    from context_fixture import authority
    from eaief.context import ContextService
    from eaief.context.quantity import read_register_quantity
    from unittest.mock import patch
    fields=study.read(CHECK/"protocol.json")["fields"]
    cases=[deepcopy(c) for c in study.read(CHECK/"questions.json")[:len(CASES)]]
    for idx,case in enumerate(cases):
        case["case"]="grant-"+CASES[idx]
    results=[]
    with authority(ROOT/".runtime/verified",study.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases) as env:
        def no_model(*args):
            raise AssertionError("deterministic register read contacted model")
        service=ContextService(env["catalog"],env["gate"],work/"checks.sqlite",no_model,env["resolve_credential"])
        for name,c in zip(CASES,cases,strict=True):
            task,unit,field=c["case"],c["unit"],fields[c["family"]]
            reference=service.prepare(task,c["question"],"full")
            positive=service.read_register_quantity(reference,field,unit)
            assert positive["state"]=="cited" and positive["witnesses"]
            def read_bound(ref,which,measure):
                try:
                    return service.read_register_quantity(ref,which,measure)
                except (PermissionError,ValueError) as exc:
                    return {"state":"denied","reason":str(exc)}
            if name=="ordinary":
                result=read_register_quantity(service,reference,field,unit)
                assert result==positive
            if name=="scoped_field":
                env["grant"](task,2,{"register_quantity":{"field":"held for another field","unit":unit}})
                reference=service.prepare(task,c["question"],"full")
                result=read_bound(reference,field,unit)
            if name=="unsupported":
                result=read_bound(reference,"unregistered field",unit)
            if name=="gate_revocation":
                env["gate_db"].execute("UPDATE grants SET enabled=0 WHERE task=?",(task,))
                result=read_bound(reference,field,unit)
            if name=="grant_revocation":
                env["grant"](task,2,{"allow":False})
                result=read_bound(reference,field,unit)
            if name=="cross_tenant":
                result=read_bound(dict(reference,tenant="site_west"),field,unit)
            if name=="source_changed":
                source=positive["witnesses"][0]["source"]["id"]
                obj=c["snap"]["items"][int(source.rsplit("-",1)[-1])]
                env["item"](task,source,dict(obj,tenant="site_east",approved=False),2,authorized=False)
                result=read_bound(reference,field,unit)
            if name=="during_read":
                native=service._open
                def open_and_revoke(ref):
                    view=native(ref)
                    env["gate_db"].execute("UPDATE grants SET enabled=0 WHERE task=?",(task,))
                    return view
                with patch.object(service,"_open",side_effect=open_and_revoke):
                    result=read_bound(reference,field,unit)
            if name!="ordinary":
                assert result["state"] in ("unresolved","denied") and "value" not in result and "witnesses" not in result,name
            results.append(dict(check=name,reference=reference,precondition=positive,result=result))
        assert not env["receiver"]
    study.save("live-authority.json",dict(at=study.stamp(),candidate=study.ref(PKG),checks=results,model_requests=0))


def run_quantity():
    study.OUT=CHECK
    CHECK.mkdir(exist_ok=True)
    plan=protocol()
    study.save("protocol.json",plan)
    if not (CHECK/"questions.json").exists():
        (CHECK/"questions.json").write_bytes((prior.OUT/"questions.json").read_bytes())
    study.save("start.json",dict(at=study.stamp(),protocol=study.ref(CHECK/"protocol.json")))
    with TemporaryDirectory(prefix="eaief016-quantity-") as tmp:
        work=Path(tmp).resolve()
        app=work/"distribution";app.mkdir()
        prior.candidate_env.CANDIDATE=PKG
        prior.candidate_env.stage(app,"trial")
        subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,"child",str(app),str(work)],cwd=ROOT,check=True)
    rows=study.read(CHECK/"raw.json")
    oracle=study.read(prior.OUT/"answers.json")
    cases={c["case"]:c for c in study.read(CHECK/"questions.json")}
    keys=set()
    for row in rows["records"]:
        c=cases[row["case"]]
        result=row["actual"]
        expected=c["options"]["ABC".index(oracle[c["case"]])]
        assert (result["state"],result["value"],result["unit"],result["field"])==("cited",str(expected),c["unit"],plan["fields"][c["family"]])
        assert result["context"]==row["semantic_sha256"] and result["witnesses"]
        for pair in result["witnesses"]:
            assert any([pair["source"],pair["evidence"]]==[d["source_ref"],d["evidence_ref"]] for d in row["candidate_inputs"])
        keys.add((row["case"],row["arm"]))
    assert len(keys)==len(rows["records"])==144 and len(rows["negative"])==15
    assert all(r["actual"]["state"]=="unresolved" and "value" not in r["actual"] for r in rows["negative"])
    study.save("result.json",dict(at=study.stamp(),candidate=study.ref(PKG),baseline=plan["baseline"],
               registered=study.ref(CHECK/"protocol.json"),opening=study.ref(CHECK/"start.json"),raw=study.ref(CHECK/"raw.json"),
               authority=study.ref(CHECK/"live-authority.json"),fixed_gold=plan["fixed_gold"],
               correct=len(keys),refused=len(rows["negative"]),authority_checks=len(CASES),model_requests=rows["model_requests"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["build","quantity","child","lifecycle","installation"])
    parser.add_argument("args",nargs="*")
    args=parser.parse_args()
    if args.action=="build":
        prior.release.build(PKG.parent,study.PACKAGE,FILES)
    elif args.action=="child":
        app,work=map(Path,args.args)
        study.OUT=prior.OUT=CHECK
        prior.execute(app,work)
        extra=work/"additional";extra.mkdir()
        live_checks(app,extra)
    elif args.action=="quantity":
        run_quantity()
    elif args.action=="lifecycle":
        with TemporaryDirectory(prefix="eaief016-deploy-") as tmp, ZipFile(PKG) as z:
            home=Path(tmp)
            for name in ("manager.py","profiles.json","schema.sql"):
                (home/name).write_bytes(z.read("ops/deploy/"+name))
            sys.path.insert(0,str(home))
            import manager
            runpy.run_path(str(ROOT/"tests/deploy/lifecycle.py"))["run"](ROOT/".runtime/verified",OUT/"lifecycle")
    else:
        sys.path.insert(0,str(ROOT/"tests/reference_revision"))
        import launcher_shutdown as launcher
        class InstallPaths:
            def __truediv__(self,node):
                return {"launcher-shutdown-regression":OUT/"installation","reference-product-012":PKG.parent}[node]
        launcher.RUN=InstallPaths()
        for variant in ("registered","isolated"):
            launcher.run("016",variant)
