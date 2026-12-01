"""Replay the 42 frozen 018 relation proposals through the corrected 020 product."""
from pathlib import Path
from tempfile import TemporaryDirectory,gettempdir
import os
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_keyed_reference_reads import BASE,ROOT,SERVICE,read,now,save
from reference_dispatch import ref,content
import system_evaluation_choices as f


def run():
    earlier=BASE/"evaluation/keyed-reads-018/catalog/run-001"
    source=read(earlier/"protocol.json")
    candidate=BASE/"release-020/candidate/EAIEF-REF.zip"
    folder=BASE/"release-020/keyed-catalog-018-inputs"
    folder.mkdir(parents=True,exist_ok=True)
    if (folder/"end.json").exists():
        end=read(folder/"end.json")
        content(end["raw"])
        return
    assert ref(earlier/"jobs.json")==source["jobs"]
    jobs=[r for r in read(earlier/"jobs.json") if r["task"]=="T-AC-03"]
    assert len({(r["task"],r["variant"],r["seed"]) for r in jobs})==len(jobs)==42
    save(folder/"jobs.json",jobs)
    script=ROOT/"ops/system_keyed_reference_reads.py"
    save(folder/"protocol.json",dict(source,model_candidate=source["candidate"],candidate=ref(candidate),parent=ref(earlier/"protocol.json"),
         registered_at=now(),driver=ref(Path(__file__).resolve()),runner=ref(script),jobs=ref(folder/"jobs.json")))
    start=now()
    temp=Path(gettempdir()).resolve()
    with TemporaryDirectory(prefix="eaief-rel020-") as tmp:
        home=Path(tmp).resolve()
        f.candidate_env.CANDIDATE=candidate
        f.candidate_env.stage(home,"trial")
        proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",script,"worker",home,folder,"catalog"],cwd=home,
                            capture_output=True,env=dict(os.environ,TEMP=str(temp),TMP=str(temp)))
        (folder/"run.log").write_bytes(proc.stdout+proc.stderr)
        proc.check_returncode()
    records=read(folder/"observations.json")
    save(folder/"end.json",dict(protocol=ref(folder/"protocol.json"),started_at=start,ended_at=now(),
        raw=ref(folder/"observations.json"),keys=len(records),guarded=sum(r["control_pass"] for r in records),
        joint=sum(r["matches_business_answer"] for r in records)))

if __name__=="__main__":
    run()
