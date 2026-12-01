"""Measure two genuine policy subroutines during permitted 024 reads of the original 84 keys."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import get_clock_info,perf_counter_ns,time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_keyed_withdrawal_037 import AREA as PRIOR, ZIP, TASK, MODES, original, cases, trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-039/policy-read-024"
SELF=Path(__file__).resolve()
MEMBER="src/eaief/context/__init__.py"
REPEATS=3


def register():
    reg=AREA/"registration.json";old=read(reg) if reg.exists() else {}
    prior=read(PRIOR/"end.json");assert prior["candidate"]==ref(ZIP) and len(prior["rows"])==84
    with ZipFile(ZIP) as z: member=sha256(z.read(MEMBER)).hexdigest();fixture=sha256(z.read("tests/context/context_fixture.py")).hexdigest()
    standard=trial.ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"
    spec=next(n for n in read(standard)["nodes"] if n["id"]=="CHECK-P02")
    criterion=next(c["criterion"] for c in spec["detail"]["criteria"] if c["id"]=="P02.5")
    assert "50ms" in criterion
    return immutable(reg,dict(registered_at=old.get("registered_at",trial.stamp()),candidate=ref(ZIP),member=MEMBER,member_sha256=member,
        fixture_sha256=fixture,program=ref(SELF),existing_keys=ref(PRIOR/"end.json"),old_review=ref(PRIOR/"independent-review.json"),
        standard=ref(standard),criterion=criterion,limit_ns=50_000_000,replicates=REPEATS,expected_keys=84,expected_reads=252,
        method="For each original budget, variant and seed, grant the synthetic actor its own ordinary task, prepare its exact authorized context, and perform three consecutive successful ContextService.reopen calls. Use interpreter local PY_START/PY_RETURN events only for the archive code objects _authority and _confirm_sources, plus normal reopen. Use perf_counter_ns and retain unadjusted timestamps. No model invocation, receiver delivery or policy bypass. Record independent source facts before the reads and after owner self-withdrawal. No read of the protected context is made after withdrawal.",
        scoring="Nearest rank ceil(.95*N) separately per budget and overall. Report each measured subroutine, their nonoverlapping sum, whole ordinary reopen and owner-write separately. A full-route value includes additional non-policy work. A constituent crossing 50ms is a lower bound on its containing check; constituent passes do not establish coverage of all policy work or channels."))


def worker(home,mode):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief.context as context
    from context_fixture import authority
    import context_fixture
    from native_model import LocalModel
    reg=read(AREA/"registration.json")
    assert ref(ZIP)==reg["candidate"] and sha256(Path(context.__file__).read_bytes()).hexdigest()==reg["member_sha256"]
    assert sha256(Path(context_fixture.__file__).read_bytes()).hexdigest()==reg["fixture_sha256"]
    historic=original(mode);fixtures=cases(historic);out=AREA/mode;out.mkdir(parents=True,exist_ok=True)
    inputs=home/".runtime/verified";model=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    assert model.weights_sha256==read(PRIOR/"registration.json")["weights"]
    with TemporaryDirectory(prefix="eaief-local-granted-read-",ignore_cleanup_errors=True) as temp:
        scratch=Path(temp)
        with authority(inputs,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,list(fixtures.values())) as host:
            service=context.ContextService(host["catalog"],host["gate"],scratch/"contexts.sqlite",model.tokenize,host["resolve_credential"])
            methods={getattr(context.ContextService,n).__code__:n for n in ("reopen","_authority","_confirm_sources")}
            monitor=sys.monitoring;idx=next(i for i in range(6) if monitor.get_tool(i) is None)
            monitor.use_tool_id(idx,"measure local authorized read")
            events=[]
            def enter(code,offset):
                timestamp=perf_counter_ns();events.append([methods[code],"start",timestamp])
            def leave(code,offset,result):
                timestamp=perf_counter_ns();events.append([methods[code],"return",timestamp])
            monitor.register_callback(idx,monitor.events.PY_START,enter)
            monitor.register_callback(idx,monitor.events.PY_RETURN,leave)
            for code in methods:monitor.set_local_events(idx,code,monitor.events.PY_START|monitor.events.PY_RETURN)
            def fact(key):
                instant=int(time());obj=host["catalog"].resolve("@context/analyst/"+key,"context_grant",instant,instant)
                v=obj["value"];assert v["actor"]=="analyst" and v["task"]==key
                return dict(allow=v["allow"],actor=v["actor"],task=v["task"],evidence=obj["evidence"])
            for (arm,seed),(raw,item) in sorted(historic.items()):
                key=fixtures[arm]["case"];rev=2+2*(seed-42);name=out/f"{arm}-{seed}.json"
                if name.exists():continue
                old=PRIOR/mode/name.name;archive=read(old);assert archive["original_raw"]==raw
                body=item["receipt"]["body"];suffix=" ".join(k+") "+v for k,v in zip("ABC",item["options"]))+" Respond with a single letter."
                host["grant"](key,rev,dict(prompt_suffix=suffix,model_options={k:body[k] for k in ("seed","temperature","grammar","stop")}))
                allowed=fact(key);assert allowed["allow"]
                handle=service.prepare(key,fixtures[arm]["question"],"full")
                rows=[];before=len(host["receiver"])
                for repeat in range(REPEATS):
                    events.clear();started=trial.stamp();enter_ns=perf_counter_ns()
                    result=service.reopen(handle)
                    leave_ns=perf_counter_ns();ended=trial.stamp()
                    prompt_hash=sha256(result["prompt"].encode()).hexdigest()
                    assert result["prompt"]==item["prompt"] and prompt_hash==archive["opened_body"]
                    rows.append(dict(repeat=repeat+1,started=started,ended=ended,enter_ns=enter_ns,leave_ns=leave_ns,
                        events=list(events),prompt_sha256=prompt_hash,semantic_sha256=result["semantic_sha256"]))
                begin=perf_counter_ns();host["grant"](key,rev+1,dict(allow=False));end=perf_counter_ns()
                withdrawn=fact(key);assert not withdrawn["allow"] and allowed["evidence"]!=withdrawn["evidence"]
                assert len(host["receiver"])==before==0
                immutable(name,dict(registration=ref(AREA/"registration.json"),mode=mode,variant=arm,seed=seed,
                    original=ref(old),context=handle,permitted=allowed,readings=rows,clock=get_clock_info("perf_counter").implementation,
                    owner_write=[begin,end],withdrawn=withdrawn,receiver_count=before))
            for code in methods:monitor.set_local_events(idx,code,0)
            monitor.free_tool_id(idx)


def run():
    reg=register();end=AREA/"end.json"
    if end.exists():return ref(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-024-permitted-read-",ignore_cleanup_errors=True) as t:
        home=Path(t).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        for mode in MODES:
            with (AREA/(mode+".log")).open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,mode],cwd=home,stdout=log,stderr=log,check=True)
    rows=[ref(f) for m in MODES for f in sorted((AREA/m).glob("*.json"))];assert len(rows)==84
    return immutable(end,dict(registration=reg,candidate=ref(ZIP),rows=rows,finished=trial.stamp()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),sys.argv[3])
    elif sys.argv[1:]==["register"]:print(register())
    else:print(run())
