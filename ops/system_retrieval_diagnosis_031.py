"""Isolate record text and envelope labels on every discordant 030 gate pair."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import ROOT, now, ref
from verify_system_original_quality_025 import load
from verify_system_reuse import checked, read
from verify_system_root_causes_025 import immutable

BASE=ROOT/"evidence/system-revision/005"
AREA=BASE/"remediation-031/diagnosis"
OLD=BASE/"remediation-030/review/overall-gate.json"
ARMS=("baseline","D_full")
LAYOUTS=("baseline_original","full_original","text_only_change","label_only_change","context_lines","business_lines")


def split_record(prompt):
    head,rest=prompt.split("Authorized records:\n")
    record,tail=rest.split("\nQuestion:\n")
    return head+"Authorized records:\n",json.loads(record),"\nQuestion:\n"+tail


def rows():
    gate=read(OLD)
    for mode,stats in gate["regimes"].items():
        cells=load(stats["evidence"])
        points={(x["task"],x["arm"],x["seed"]):x for x in stats["keys"]}
        for task,seed in sorted({(t,s) for t,_,s in points}):
            base,full=[cells[task,arm,seed][1] for arm in ARMS]
            b,f=[points[task,arm,seed] for arm in ARMS]
            assert b["raw"]==cells[task,"baseline",seed][0] and f["raw"]==cells[task,"D_full",seed][0]
            assert b["expected"]==f["expected"] and base["options"]==full["options"]
            bh,bd,bt=split_record(base["prompt"]);fh,fd,ft=split_record(full["prompt"])
            assert (bh,bt)==(fh,ft) and {k for k in bd if bd[k]!=fd[k]}=={"scope","root","text"}
            assert bd["text"]=="No retrieved records." and base["operations"]==[] and full["operations"]
            assert base["receipt"]["body"] | {"prompt":None} == full["receipt"]["body"] | {"prompt":None}
            line=fd["text"].splitlines()
            assert line[0].startswith("Session history:") and line[1].startswith("Coverage:") and len(line)>2
            prompts=dict(baseline_original=base["prompt"],full_original=full["prompt"])
            for condition,doc in (("text_only_change",dict(bd,text=fd["text"])),
                                  ("label_only_change",dict(fd,text=bd["text"])),
                                  ("context_lines",dict(fd,text="\n".join(line[:2]))),
                                  ("business_lines",dict(fd,text="\n".join(line[2:])))):
                rendered=json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":")).replace("<","\\u003c").replace(">","\\u003e")
                prompts[condition]=fh+rendered+ft
            yield (mode,task,seed),b,f,base,full,prompts


def run():
    sys.path.insert(0,str(ROOT/"tests/context"))
    from native_model import LocalModel
    tmp=Path(gettempdir())
    model=LocalModel(ROOT/".runtime/verified",tmp/"e3q11-llama",tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    reg=AREA/"registration.json"
    study=[r for r in rows() if r[1]["correct"]!=r[2]["correct"]]
    plan=immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else now(),program=ref(Path(__file__).resolve()),
        original=ref(OLD),model=model.weights_sha256,keys=[r[0] for r in study],conditions=LAYOUTS,
        method="Replay every discordance, including improvements. Cross the exact text and scope/root labels inside the synthetic model envelope; separately retain only the coverage/session lines or business lines at the original full labels. The remaining message and model settings are held fixed. These interventions do not change production authorization and do not count towards qualification."))
    raw=AREA/"receiver.sqlite"
    if (AREA/"end.json").exists():
        end=read(AREA/"end.json")
        assert end["registration"]==plan and end["raw"]==ref(raw)
        return ref(AREA/"end.json")
    with closing(sqlite3.connect(raw)) as db, model.server() as infer:
        db.execute("CREATE TABLE IF NOT EXISTS cells(mode,task,seed,condition,started,finished,raw BLOB,sha256,PRIMARY KEY(mode,task,seed,condition))")
        for k,b,f,base,full,prompts in study:
            for condition,prompt in prompts.items():
                ident=(*k,condition)
                if db.execute("SELECT 1 FROM cells WHERE mode=? AND task=? AND seed=? AND condition=?",ident).fetchone():
                    continue
                tokens=model.tokenize(prompt)
                body=dict(full["receipt"]["body"],prompt=tokens)
                assert len(tokens)+body["n_predict"]<=1024
                if condition in LAYOUTS[:2]:
                    prior=base if condition=="baseline_original" else full
                    assert body==prior["receipt"]["body"]
                start=now()
                wire=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
                response=infer(wire)
                assert response["tokens_evaluated"]==len(tokens) and not response["truncated"]
                record=json.dumps(dict(prompt=prompt,body=body,response=response,submitted_sha256=sha256(wire).hexdigest()),ensure_ascii=False).encode()
                with db:
                    db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?,?)",(*ident,start,now(),record,sha256(record).hexdigest()))
        assert db.execute("SELECT count(*) FROM cells").fetchone()[0]==len(study)*len(LAYOUTS)
    return immutable(AREA/"end.json",dict(finished=now(),registration=plan,raw=ref(raw)))


if __name__=="__main__":
    print(run())
