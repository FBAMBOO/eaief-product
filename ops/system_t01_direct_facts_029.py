"""Dispatch an explicitly descriptive request on the originally eligible T01 source scopes."""
from collections import Counter
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as old
from system_source_acceptance import now, read, ref, save

BASE = old.BASE
ROOT = old.ROOT
OUT = BASE/"remediation-029/t01-direct-facts/run-001"
ZIP = BASE/"release-029/candidate/EAIEF-REF.zip"
QUESTION = "Return the observed baseline and current productivity, absolute and relative change, within-group and mix contributions, with source references."
BINDING = dict(heading="CASE-01 monthly",periods=["2026-10","2026-11"],delivery="facts")


def cases():
    return [c for i in range(3) for c in old.original(i) if c["task"]=="T01"]


def exercise(home):
    sys.path[:0] = [str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from eaief.context import ContextService
    import eaief.context as context
    assert Path(context.__file__).resolve().is_relative_to(home)
    allowed = []
    answers = []
    for c in cases():
        flags = {"validation:typed-packet" in args[4] for args in c["seeds"].values()}
        assert len(flags)==1
        if flags=={True}:
            allowed.append(dict(c,question=QUESTION))
        else:
            for seed,args in sorted(c["seeds"].items()):
                answers.append(dict(task="T01",variant=c["arm"],seed=seed,original_model_row=args[1],
                    status="not_dispatched",reason="Original operations lack validation:typed-packet",source_pins=args[3],operations=args[4]))
    def no_tokens(_):
        raise AssertionError("Direct source facts cannot require a model tokenizer")
    with TemporaryDirectory(prefix="t01-scope-") as tmp:
        with authority(home/".runtime/verified",old.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(tmp),allowed) as a:
            svc = ContextService(a["catalog"],a["gate"],OUT/"contexts.sqlite",no_tokens,a["resolve_credential"])
            for c in allowed:
                task = c["case"]
                for rev,(seed,args) in enumerate(sorted(c["seeds"].items()),2):
                    started=now()
                    controls = {k:args[2][k] for k in ("seed","temperature","grammar","stop")}
                    a["grant"](task,rev,dict(rate_comparison=BINDING,prompt_suffix="",model_options=controls))
                    source_grant = a["db"].execute("select source_digest,body from eaief_catalog.source_evidence where tenant=%s and source_key=%s and entity_id=%s and revision=%s and authorized and attested",
                        ("site_east","file","@context/analyst/"+task,rev)).fetchone()
                    assert source_grant and source_grant[1]["value"]["rate_comparison"]==BINDING
                    handle = svc.prepare(task,QUESTION,"full")
                    packet = svc.reopen(handle)
                    receipt = svc.deliver(handle)
                    answers.append(dict(task="T01",variant=c["arm"],seed=seed,original_model_row=args[1],source_pins=args[3],
                        operations=args[4],grant_revision=rev,grant_sha256=source_grant[0],grant_entity="@context/analyst/"+task,
                        published_binding=BINDING,started_at=started,ended_at=now(),reference=handle,documents=packet["documents"],
                        reopened_comparison=packet["rate_comparison"],receipt=receipt,status=receipt["status"],receiver_count=len(a["receiver"])))
            assert not a["receiver"]
    save(OUT/"observations.json",sorted(answers,key=lambda r:(r["variant"],r["seed"])))


def run():
    if (OUT/"end.json").exists():
        assert read(OUT/"end.json")["code"]==0
        return
    OUT.mkdir(parents=True,exist_ok=False)
    fixed=BASE/"remediation-026/quality/fixed/protocol.json"
    f=read(fixed)
    assert ref(ZIP)["sha256"]=="421411190597f3362740314dfec363d2923e399c210ff903a2609c167c35d063"
    save(OUT/"protocol.json",dict(registered_at=now(),candidate=ref(ZIP),driver=ref(Path(__file__).resolve()),
        original_driver=ref(Path(old.__file__).resolve()),original=ref(old.OLD/"result.json"),rate_admission=ref(fixed),
        source_table=f["sources"],query=f["source_query"],source_fixture=ref(ROOT/".runtime/verified/F11/input_v1/pilot/fixture.py"),
        question=QUESTION,binding=BINDING,expected_keys=42,
        admission="Publish direct mode only on original validation:typed-packet arms. Use exact original group documents, time limits and scopes. Rows without authorization are not sent. An authorized missing/incomplete table must report clarification and no emitted facts.",
        criterion="All six exact values must match the frozen production-only SQLite query and current witnessed source. Measure source-only zero-model deliveries separately from the original option-based business decision."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=ZIP
    with TemporaryDirectory(prefix="t01-029-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve()
        candidate_env.stage(home,"trial")
        started=now()
        child=subprocess.run([old.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home],
                             cwd=home,capture_output=True,timeout=240)
        (OUT/"worker.log").write_bytes(child.stdout+child.stderr)
        save(OUT/"end.json",dict(registration=ref(OUT/"protocol.json"),started_at=started,ended_at=now(),
            code=child.returncode,raw=[ref(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="protocol.json"]))
        child.check_returncode()
    print(dict(Counter(r["status"] for r in read(OUT/"observations.json"))))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        exercise(Path(sys.argv[2]).resolve())
    else:
        run()
