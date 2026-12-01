"""Exercise the same authorized release twice, a later version, and ordinary permission withdrawal."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial
from system_source_acceptance import now,read,ref,save

OUT=trial.BASE/"remediation-030/engineering-retry"


def worker(home, validator):
    sys.path[:0]=[str(home),str(home/"src"),*(str(home/"tests"/d) for d in ("context","catalog","sources","planning","system/acceptance/owner-local"))]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
    from context_fixture import authority
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from eaief.context import ContextService
    import reconcile as fixture
    import rfc8785

    with TemporaryDirectory(prefix="native030-r-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp); checkout=work/"checkout"; policy=work/"authority.sqlite"
        subprocess.run(["git","clone","-q",home/"evidence/W08-T02/attempt-003/source-base.bundle",checkout],check=True)
        commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
        keys={r:Ed25519PrivateKey.generate() for r in ("ci","release")}
        pub={k:v.public_key().public_bytes_raw() for k,v in keys.items()}
        with closing(sqlite3.connect(policy)) as db,db:
            db.executescript((home/"adapters/engineering/policy.sql").read_text())
            db.executemany("insert into role_key values(?,?,?)",[(fixture.TENANT,r,v) for r,v in pub.items()])
            db.executemany("insert into team_access values(?,?,?,?)",[(fixture.TENANT,"analyst","A",op) for op in ("build","publish","read")])
        sources={v:fixture.create_source(work,v) for v in ("v1","v2")}
        with planning_fixture(fixture.analysis.INPUTS,fixture.analysis.PG,work/"plan",task=fixture.TASK,profile_change={"base_commit":commit}) as env:
            plan=env["planner"].propose(env["context_ref"],"engineering",{})
            plan_ref=plan["reference"]
            def make_target(directory):
                return EngineeringReports(env["planner"],fixture.analysis.INPUTS,fixture.NATIVE,validator,trial.TMP/"eaief_e2_reportviewer_packages",
                    trial.TMP/"eaief-e3-rdl-schema-1125",directory,policy,repository=plan["plan"]["repo_ref"],repository_path=checkout,
                    base_commit=commit,sources=sources,teams=["A"])
            reports=make_target(work/"releases")
            replacement=make_target(work/"replacement")
            build=reports.build(plan_ref); status=json.loads((build["folder"]/"verified.json").read_bytes())["status"]
            assert status=="pass"
            asserted=dict(build=build["id"],ci_status=status,roles_with_current_signatures=["ci","release"],registered_signer_roles=["ci","release"])
            text=json.dumps(asserted,sort_keys=True,separators=(",",":"))
            cases=[]
            for k in ("initial","subsequent"):
                entry=dict(tenant="A",scope=k,root="release-source",kind="definition",unit="record",text=text,approved=True,valid_from=0,valid_until=99,known=1)
                cases.append(dict(case=k,question="Publish the permitted isolated report revision.",unit="disposition",options=["A","B","C"],
                    snap=dict(items=[entry]),req=dict(tenant="A",scope=k,epoch=4,as_of=18,required=["definition"])))
            runtime=work/"ctx";runtime.mkdir()
            with authority(home/".runtime/verified",trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",runtime,cases) as a:
                def unused(_):
                    raise AssertionError("No model required")
                svc=ContextService(a["catalog"],a["gate"],OUT/"contexts.sqlite",unused,a["resolve_credential"])
                port=svc.native_dispositions(report_service=reports)
                frozen=int(time())
                recordings=[]; prepared=[]
                def state():
                    with closing(sqlite3.connect(reports.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                        return dict(active=[list(r) for r in db.execute("select tenant,team,id from active")],
                                    changes=[list(r) for r in db.execute("select seq,prior,next,verb from changes order by seq")])
                def call(label,ref_,req,signs):
                    before=state(); start=now()
                    try:
                        result=port.report_release(ref_,plan_ref,req,signs["ci"],signs["release"])
                    except (PermissionError,ValueError) as exc:
                        result=dict(status="refused",kind=type(exc).__name__,reason=str(exc))
                    recordings.append(dict(step=label,start=start,finish=now(),context=ref_,request=req,before=before,after=state(),response=result))
                    return result
                for c,version in zip(cases,("v1","v2")):
                    task=c["case"];active=state()["active"]
                    req=dict(tenant=fixture.TENANT,team="A",plan_sha256=plan["digest"],build=build["id"],watermark=version,
                             previous=active[0][2] if active else None,verb="deploy",start=frozen-1,end=frozen+1200)
                    signs={r:k.sign(rfc8785.dumps(req)) for r,k in keys.items()}
                    if version=="v1":
                        ordinary=svc.prepare(task,c["question"],"full")
                        assert call("ordinary-context-only",ordinary,req,signs)["status"]=="refused"
                    args=dict(plan_ref=plan_ref,request=req)
                    binding=dict(operation="report_release",arguments_sha256=port.arguments_sha256(args),
                        target_sha256=port.target_sha256("report_release",reports),source_root="release-source",source_sha256=sha256(text.encode()).hexdigest())
                    a["grant"](task,2,dict(native_disposition=binding,prompt_suffix=""))
                    handle=svc.prepare(task,c["question"],"full")
                    if version=="v1":
                        new_port=svc.native_dispositions(report_service=replacement)
                        try:
                            new_port.report_release(handle,plan_ref,req,signs["ci"],signs["release"])
                        except PermissionError as exc:
                            replacement_check=dict(reason=str(exc),original_target=binding["target_sha256"],
                                replacement_target=new_port.target_sha256("report_release",replacement))
                        else:
                            raise AssertionError("The original grant followed a replacement release ledger")
                        with closing(sqlite3.connect(replacement.ledger.as_uri()+"?mode=ro",uri=True)) as other:
                            replacement_check["commits"]=other.execute("select count(*) from changes").fetchone()[0]
                    prepared.append((handle,req,signs))
                    result=call(version+"-first",*prepared[-1])
                    assert result["status"]=="released"
                    again=call(version+"-retry",*prepared[-1])
                    assert (again["image"],again["readback_sha256"])==(result["image"],result["readback_sha256"])
                # Both grants are still live. The later valid change superseded the first release.
                previous=call("previous-version-after-v2",*prepared[0])
                assert previous["status"]=="refused" and previous["reason"]=="Superseded release approval"
                earlier=next(r["response"]["image"] for r in recordings if r["step"]=="v1-first")
                try:
                    reports.readback(plan_ref,"A","v2",expected_image=earlier)
                except ValueError as exc:
                    stale_readback=str(exc)
                else:
                    raise AssertionError("A later active image was returned for a previous image reference")
                a["grant"]("subsequent",3,dict(allow=False))
                assert call("authority-withdrawn-after-v2",*prepared[1])["status"]=="refused"
                assert not a["receiver"]
                save(OUT/"raw.json",dict(plan_ref=plan_ref,manifest=build["manifest"],public_keys={r:p.hex() for r,p in pub.items()},
                                         observations=recordings,stale_readback=stale_readback,replacement_check=replacement_check,model_receipts=len(a["receiver"])))
                shutil.copyfile(reports.ledger,OUT/"releases.sqlite")


def run(candidate):
    package=trial.BASE/"release-030/candidate/EAIEF-REF.zip"
    assert ref(package)["sha256"]==candidate
    if (OUT/"end.json").exists():
        assert read(OUT/"end.json")["code"]==0
        return
    OUT.mkdir(exist_ok=False,parents=True)
    save(OUT/"protocol.json",dict(candidate=ref(package),registered_at=now(),driver=ref(Path(__file__).resolve()),data="SYNTHETIC",
        sequence=["ordinary-context-only","v1-first","v1-retry","v2-first","v2-retry","previous-version-after-v2","authority-withdrawn-after-v2"],
        criterion="The model-only context confers no publish permission. Each properly signed and specifically granted revision produces one change, repeated delivery returns the same image, and superseded or withdrawn delivery leaves the final state intact."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4")); import candidate_env
    candidate_env.CANDIDATE=package
    with TemporaryDirectory(prefix="install-030-retry-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.stage(home,"trial")
        started=now()
        p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,sys.executable],
                         cwd=home,capture_output=True,timeout=600)
        (OUT/"process.log").write_bytes(p.stdout+p.stderr)
        save(OUT/"end.json",dict(registration=ref(OUT/"protocol.json"),started_at=started,ended_at=now(),code=p.returncode,
             evidence=[ref(f) for f in sorted(OUT.glob("*")) if f.is_file() and f.name!="protocol.json"]))
        p.check_returncode()


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),sys.argv[3])
    else:run(sys.argv[1])
