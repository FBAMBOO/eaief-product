"""Re-run the original CASE-02, AC04 and AC08 paths and one metered, received model request."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_release_018_cards as cards
from system_release_018_checks import CARDS,DATA,WITHDRAW
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def positive(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    sample=next(r for r in read(DATA) if r["case"]=="2812b1e774dc20")
    actor=sample["case"];tmp=Path(gettempdir()).resolve();inputs=home/".runtime/verified"
    model=LocalModel(inputs,tmp/"e3q11-llama",tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    with TemporaryDirectory(dir=home) as t,model.server() as native:
        folder=Path(t)
        with authority(inputs,tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",folder,[sample],on_receive=lambda task,method,raw:native(raw)) as env:
            svc=ContextService(env["catalog"],env["gate"],folder/"packets.sqlite",model.tokenize,env["resolve_credential"])
            r=svc.prepare(actor,sample["question"],"reference");opened=svc.reopen(r);response=svc.deliver(r)
            witness=env["receiver"][0]
            assert len(env["receiver"])==1 and response["body_sha256"]==witness["sha256"] and response["input_tokens"]==len(witness["body"]["prompt"])==len(model.tokenize(opened["prompt"]))
            assert response["response"]["tokens_predicted"]>0 and response["cost_minor_units"] is None
            env["grant"](actor,2,{"token_budget":1})
            try:svc.deliver(svc.prepare(actor,sample["question"],"reference"))
            except (ValueError,PermissionError) as err:denial=str(err)
            else:raise AssertionError("Critical context exceeded available budget")
            assert len(env["receiver"])==1
            save(out/"native.json",dict(reference=r,visible=opened["context"],prompt=opened["prompt"],receipt=response,
                native_receiver=witness,after_tight_budget=len(env["receiver"]),refusal=denial,source_pins=model.pins))
def run(ver,tag):
    release,pkg=paths(ver);out=release/"context-release-gates"/tag;out.mkdir(parents=True)
    original=read(CARDS)["tasks"];nodes=["W12-T06","W12-A04","W12-A08"];tasks={c["id"]:c for c in original if c["id"] in nodes}
    old=BASE/"release-018/regression/run-001/protocol.json";graph=ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"
    groups=("catalog","epochs","time-boundary","temporal-replay","gates")
    save(out/"protocol.json",dict(candidate=ref(pkg),registered_at=now(),ledger=read(BASE/"dispatch/current.json")["ledger"],nodes=nodes,data=ref(DATA),runner=ref(SELF),
        tasks=tasks,dag=ref(graph),prior_inputs=ref(old),old_registrations={g:ref(cards.registration(g)) for g in groups},tools=[ref(WITHDRAW),ref(Path(cards.__file__))],
        expected="Earliest original 21-step CASE-02 order and raw hashes/branches; full synthetic temporal, gate and budget predicates; withdrawal blocks old reopen and delivery, one true under-budget Qwen completion and no new receipt following budget reduction."))
    start=now();reg=ref(out/"protocol.json");save(out/"start.json",dict(started_at=start,candidate=ref(pkg),registration=reg));cards.PKG=pkg
    def trial(group):
        if group in groups:return cards.worker(group,out)
        folder=out/group;folder.mkdir();begin=now()
        with TemporaryDirectory(prefix="ctx024-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=pkg;cards.candidate_env.stage(home,"trial")
            raw=folder/"raw";tt=str(Path(gettempdir()).resolve());env={**os.environ,"TEMP":tt,"TMP":tt,"EAIEF_TRACE_READ_TOKEN":secrets.token_urlsafe(32)}
            if group=="CASE-02":cmd=[home/"integrations/20261130/analysis-cases/run.py",group,raw]
            elif group=="withdrawal":raw.mkdir();cmd=[WITHDRAW,home,raw,DATA]
            else:raw.mkdir();cmd=[SELF,"positive",home,raw]
            process=subprocess.run([SERVICE,"-I","-B","-X","utf8",*cmd],env=env,cwd=ROOT,capture_output=True,timeout=750)
            (folder/"process.log").write_bytes(process.stdout+process.stderr)
        if not process.returncode:
            if group=="CASE-02":
                rows=read(raw/"observations.json");manifest=read(raw/"manifest.json")
                assert [r["step"] for r in rows]==[s["run_id"] for s in tasks["W12-T06"]["case_spec"]["steps"]]
                assert all(r["observed"] for r in rows) and len(rows)==manifest["steps"]==21
                for name,h in manifest["raw"].items():assert ref(raw/name)["sha256"]==h
            elif group=="withdrawal":
                m=read(raw/"observations.json");assert m["received_before"]==m["received_after"]==1 and set(m["old_context"])=={"reopen","deliver"}
                assert m["original_history"][0]==m["history_after"][0] and all(not v[0] for v in m["source_rows"])
        status="OBSERVED" if not process.returncode else "ERROR"
        save(folder/"end.json",dict(registration=reg,candidate=ref(pkg),started_at=begin,ended_at=now(),code=process.returncode,status=status,raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
        return status
    all_groups=["CASE-02","withdrawal","budget-delivery",*groups]
    with ThreadPoolExecutor(3) as pool:status=dict(zip(all_groups,pool.map(trial,all_groups)))
    save(out/"execution.json",dict(candidate=ref(pkg),registration=reg,started_at=start,ended_at=now(),groups={k:ref(out/k/"end.json") for k in status},status=status))
    assert set(status.values())=={"OBSERVED"},status
if __name__=="__main__":
    if sys.argv[1]=="positive":positive(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run(*sys.argv[1:])

