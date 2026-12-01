"""Extend a qualified 035/7B trial to all fourteen frozen arms using the original source program."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import AREA,DESCRIPTOR,GATE,ZIP,bind_host,gate,trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

HERE=AREA/"matrix"
SOURCE=gate.reference


def design():
    here=HERE/"protocol.json"
    primary=read(GATE/"registration.json")
    modes=primary["sources"]
    manifests=[read(checked(modes[m]["frozen_fields"]["population"])) for m in SOURCE.MODES]
    assert manifests[0]==manifests[1]
    pop=manifests[0]
    arms=pop["variants"]
    assert len(arms)==len(set(arms))==14 and len(set(pop["task_ids"]))==24 and len(set(pop["seeds"]))==3
    primary_arms=primary["arms"]
    assert set(primary_arms)=={"baseline","D_full"}
    HERE.mkdir(parents=True,exist_ok=True)
    return immutable(here,dict(registered_at=read(here)["registered_at"] if here.exists() else trial.stamp(),
        parent_protocol=ref(GATE/"registration.json"),candidate=ref(ZIP),descriptor=ref(DESCRIPTOR),
        driver=ref(Path(__file__).resolve()),source_execution=primary["source_execution"],native_driver=primary["native_driver"],
        source_builder=primary["source_builder"],sources=modes,arms=arms,tasks=pop["task_ids"],seeds=pop["seeds"],
        reused_arms=primary_arms,fresh_arms=[a for a in arms if a not in primary_arms],per_regime=1008,
        dataset=primary["public_metadata"],cost_ceiling=read(checked(modes["fixed"]["parent"]))["cost_ceiling"],
        entry="Require the same 035/7B descriptor, both original and fresh two-arm noninferiority regimes, current CR-F2-005 automatic model and evaluation entries, completed single-receiver diagnostic. Read all evidence before opening any receiver.",
        rule="Use the complete 24-task frozen population, 14 original arms, 3 seeds, both budgets. Reuse 288 original native two-arm measurements and execute 1728 other model decisions or record actual budget refusals. Missing or truncated is zero. No cross-model transfer. Use the original paired task bootstrap (9246; 10000) and lower bound -0.05 for noninferiority, >0 for superiority. Report all contrasts and resources. Business operations require separate actual effects."))


def admit():
    proof=ref(AREA/"review/two-arm-qualification.json")
    grade=read(checked(proof))
    assert grade["subject"]==ref(DESCRIPTOR) and grade["package"]==ref(ZIP) and grade["matrix_quality_admitted"]
    assert grade["subqualification"]=="PASS"
    for p in (grade["original"],grade["fresh"]):assert read(checked(p))["all_noninferior"]
    ledger=read(trial.BASE/"dispatch/current.json")["ledger"]
    snapshot=read(checked(ledger))
    for kind in ("MODEL","EVALUATION"):
        node=snapshot["nodes"]["ENTRY-I-"+kind]
        assert node["state"]=="AUTO_ADMITTED" and node["requires_run_registration"]
    return proof,ledger


def run():
    plan=design()
    design_info=read(checked(plan))
    proof,ledger=admit()
    diagnostic=ref(AREA/"attribution/end.json")
    control=read(GATE/"end.json")
    for mode in SOURCE.MODES:(HERE/mode).mkdir(exist_ok=True)
    target=HERE/"registration.json"
    old=read(target) if target.exists() else {}
    if old:
        assert old["qualification"]==proof
        ledger=old["entry_ledger"]
    reg=immutable(target,dict(design_info,protocol=plan,qualification=proof,entry_ledger=ledger,diagnostic_finished=diagnostic,
         primary_end=ref(GATE/"end.json"),registered_at=old.get("registered_at",trial.stamp())))
    public=HERE/"public-task-metadata.json"
    immutable(public,read(checked(design_info["dataset"])))
    ep=HERE/"end.json"
    if ep.exists():
        e=read(ep);assert e["registration"]==reg
        for part in e["regimes"].values():
            for links in part.values():
                for p in links:checked(p)
        return ref(ep)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    output={}
    with TemporaryDirectory(prefix="eaief-037-capability-matrix-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        for mode in SOURCE.MODES:
            folder=HERE/mode
            for lane in range(3):
                with (folder/f"worker-{lane}.log").open("ab") as log:
                    subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",mode,home,str(lane)],cwd=home,
                                   stdout=log,stderr=log,check=True)
            files=sorted(folder.glob("worker-*.sqlite"));keys=set()
            for p in files:
                with closing(sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                    assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
                    keys.update(db.execute("SELECT task,variant,seed FROM cells"))
            assert len(files)==3 and keys=={(t,a,s) for t in design_info["tasks"] for a in design_info["fresh_arms"] for s in design_info["seeds"]}
            output[mode]=dict(fresh=[ref(p) for p in files],sources=[ref(folder/f"source-{i}.json") for i in range(3)],
                              primary=control["regimes"][mode]["rows"],primary_sources=control["regimes"][mode]["sources"])
    return immutable(ep,dict(registration=reg,finished=trial.stamp(),regimes=output))


if __name__=="__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    if sys.argv[1:2]==["worker"]:
        m,home,lane=sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]);p=read(HERE/"registration.json")
        assert read(checked(p["qualification"]))["matrix_quality_admitted"] and ref(Path(__file__).resolve())==p["driver"]
        bind_host(home,HERE/m);SOURCE.AREA,SOURCE.ZIP,SOURCE.ARMS=HERE,ZIP,p["fresh_arms"]
        SOURCE.worker(m,home,lane)
    else:print(design() if sys.argv[1:]==["register"] else run())
