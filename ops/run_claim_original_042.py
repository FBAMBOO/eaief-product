"""Rebuild the original 24 tasks in the new distribution and compare both sides of its output gate."""
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_claim_replay_042 import AREA,OUT,ROOT,TEMP,checked,read,ref
SELF=Path(__file__).resolve()
ORIGINAL=OUT.parent/"remediation-041/original"


def execute(home,folder):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from eaief.context import ContextService
    plan=read(folder/"registration.json")
    prior=read(checked(plan["prior"]))
    @lru_cache(maxsize=1200)
    def ids(text):
        result=subprocess.run([plan["tokenizer"],"-m",plan["weight"],"--stdin","--ids","--no-bos","--no-escape"],
                              input=text.encode(),capture_output=True,check=True)
        return json.loads(result.stdout)
    fields=("scope","kind","unit","root","text","approved","valid_from","valid_until","known","tenant")
    with (folder/"returned.jsonl").open("x",encoding="utf8") as log:
        for mode in ("fixed","free"):
            rows={}
            for pin in prior["regimes"][mode]["rows"]:
                with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                    for task,arm,seed,raw,h in db.execute("select task,variant,seed,raw,sha256 from cells"):
                        assert sha256(raw).hexdigest()==h
                        rows[task,arm,seed]=(json.loads(raw),h)
            cases=[]
            for (task,arm,seed),(r,_) in sorted(rows.items()):
                if seed!=42:continue
                [doc]=r["evidence"]
                q=json.JSONDecoder().raw_decode(r["prompt"].split("\nQuestion:\n",1)[1])[0]
                k=task+"."+arm
                assert doc["scope"]==k
                cases.append(dict(case=k,question=q,unit="choice",options=list("ABC"),
                    req=dict(tenant=doc["tenant"],scope=k,epoch=4,as_of=18,required=["value"]),
                    snap=dict(items=[{f:doc[f] for f in fields}])))
            with TemporaryDirectory(prefix="eaief-original-claim-") as temp:
                local=Path(temp).resolve()
                with authority(home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",local,cases) as env:
                    service=ContextService(env["catalog"],env["gate"],local/"contexts.sqlite",ids,env["resolve_credential"])
                    for (task,arm,seed),(r,h) in sorted(rows.items()):
                        k=task+"."+arm
                        old=r["delivery"]; body=r["receipt"]["body"]; q=env["grants"][k]["question"]
                        env["grant"](k,2+2*(seed-42),dict(choice_options=r["options"],prompt_suffix="",token_budget=1024,
                            output_cap=body["n_predict"],model_options={key:body[key] for key in ("seed","temperature","grammar","stop")}))
                        ctx=service.prepare(k,q,"full")
                        packet=service.reopen(ctx)
                        assert packet["prompt"]==r["prompt"]
                        assert [d["source_sha256"] for d in packet["documents"]]==[d["source_sha256"] for d in r["evidence"]]
                        def send(task_id,strategy,raw):
                            assert task_id==k and strategy=="full" and sha256(raw).hexdigest()==old["body_sha256"] and json.loads(raw)==body
                            return old["response"]
                        env["handler"][0]=send
                        count=len(env["receiver"])
                        current=service.deliver(ctx)
                        assert len(env["receiver"])==count+1 and current["body_sha256"]==old["body_sha256"]
                        log.write(json.dumps(dict(task=task,mode=mode,arm=arm,seed=seed,historical=h,
                            raw=old["response"]["content"],delivered=current["response"].get("content"),
                            raw_sha=sha256(json.dumps(old["response"]).encode()).hexdigest(),wire_sha=current["body_sha256"],
                            identical_response=current["response"]==old["response"],status=current.get("status"),
                            assessment=current.get("claim_verification")))+"\n")
                        log.flush()


def run(attempt):
    from system_choice_regression_025 import stamp
    from verify_system_budget_seal_029 import TOKENIZER
    from system_capability_supply_037 import WEIGHT
    from verify_system_root_causes_025 import immutable
    assert len(attempt)==3 and attempt.isdigit()
    folder=AREA/"original-replay"/attempt;folder.mkdir(parents=True,exist_ok=True)
    if (folder/"end.json").exists():return ref(folder/"end.json")
    subject=ref(AREA/"subject.json")
    reg=immutable(folder/"registration.json",dict(program=ref(SELF),subject=subject,candidate=read(checked(subject))["candidate"],
        prior=ref(ORIGINAL/"end.json"),grade=ref(ORIGINAL/"independent-review.json"),tokenizer=str(TOKENIZER),weight=str(WEIGHT),
        registered=stamp(),verifier=ref(SELF.with_name("verify_claim_original_042.py")),logical_keys=288,
        criterion="Replay exact original submitted token IDs and registered evidence on the post-generation distribution. Resolve the real caller response against the frozen original outcome key and paired margin separately in both budgets."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-original-candidate-") as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=checked(read(checked(subject))["candidate"]);candidate_env.stage(home,"trial")
        r=subprocess.run([TEMP/"e3q11a/service/python.exe","-I","-B","-X","utf8",SELF,"worker",home,folder],capture_output=True,timeout=2200)
    (folder/"worker.log").write_bytes(r.stdout+r.stderr)
    raw=[ref(p) for p in sorted(folder.iterdir()) if p.name!="registration.json"]
    return immutable(folder/"end.json",dict(registration=reg,completed=stamp(),code=r.returncode,raw=raw))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:execute(Path(sys.argv[2]),Path(sys.argv[3]))
    else:print(run(sys.argv[1]))
