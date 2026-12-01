"""Remove or retain each individual source line and source group for every actual 035 harm."""
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import trial
from verify_system_original_quality_025 import load
from verify_system_reuse import checked,ref,read
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-037/source-row-diagnosis"
GATE=trial.BASE/"remediation-035/review/overall-gate.json"
ZIP=trial.BASE/"release-035/candidate/EAIEF-REF.zip"


def variations(prompt):
    head,rest=prompt.split("\nAuthorized records:\nSource text:\n")
    raw,tail=rest.split("\nSource attributes: ")
    rows=raw.split("\n")
    assert all(line.startswith("| ") for line in rows)
    groups=defaultdict(list)
    for i,line in enumerate(rows):
        tag=re.match(r"\| (CASE-\d\d) ",line)
        if tag:group=tag[1]
        elif line.startswith(("| Session history:","| Coverage:")):group="provenance_notes"
        else:group="unprefixed"
        groups[group].append(i)
    result={"full":list(range(len(rows))),"empty":[]}
    for label,subset in [(f"row-{i+1}",[i]) for i in range(len(rows))]+[(name,idxs) for name,idxs in groups.items() if len(idxs)>1]:
        result["only/"+label]=subset
        result["drop/"+label]=[i for i in range(len(rows)) if i not in subset]
    def render(indices):
        selected="\n".join(rows[i] for i in indices) if indices else "| No retrieved records."
        return head+"\nAuthorized records:\nSource text:\n"+selected+"\nSource attributes: "+tail
    return rows,result,{k:render(v) for k,v in result.items()}


def run(register_only=False):
    AREA.mkdir(parents=True,exist_ok=True)
    source=read(GATE);cases=[]
    for mode,g in source["regimes"].items():
        native=load(g["evidence"]);base={(r["task"],r["seed"]):r for r in g["keys"] if r["arm"]=="baseline"}
        for r in g["keys"]:
            t,s=r["task"],r["seed"]
            if r["arm"]!="D_full" or r["correct"] or not base[t,s]["correct"]:continue
            raw=native[t,"D_full",s];assert raw[0]==r["raw"]
            rows,indices,variants=variations(raw[1]["prompt"])
            cases.append((mode,t,s,raw,rows,indices,variants))
    regpath=AREA/"registration.json"
    with ZipFile(ZIP) as z:
        hp="tests/context/native_model.py"
        host=z.read(hp)
    method=immutable(regpath,dict(program=ref(Path(__file__).resolve()),registered_at=read(regpath)["registered_at"] if regpath.exists() else trial.stamp(),
        gate=ref(GATE),candidate=ref(ZIP),weights=source["model_sha256"],host_sha256=sha256(host).hexdigest(),
        keys=[list(r[:3]) for r in cases],planned=sum(len(r[6]) for r in cases),
        method="For all baseline-correct, retrieval-wrong keys in both budgets, retain or remove one original source line at a time. Repeat for each source-label group with more than one row, keeping original row order, full-arm fields, question, options and settings. Full and empty-body anchors. Never infer general efficacy from this outcome-selected diagnostic. Shorter source changes both content and input length."))
    if register_only:return method
    end=AREA/"end.json";rawfile=AREA/"receiver.sqlite"
    if end.exists():assert read(end)["raw"]==ref(rawfile);return ref(end)
    with TemporaryDirectory(prefix="locator-source-lines-") as home:
        stage=Path(home);(stage/"native_model.py").write_bytes(host);sys.path.insert(0,str(stage))
        from native_model import LocalModel
        engine=LocalModel(trial.ROOT/".runtime/verified",trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        assert engine.weights_sha256==source["model_sha256"]
        with closing(sqlite3.connect(rawfile)) as db,engine.server(profile="choice-1024-2") as infer:
            db.execute("create table if not exists observations(mode,task,seed,condition,started,ended,raw blob,sha256,primary key(mode,task,seed,condition))")
            for mode,t,s,raw,rows,indices,variants in cases:
                for condition,prompt in variants.items():
                    key=(mode,t,s,condition)
                    if db.execute("select 1 from observations where mode=? and task=? and seed=? and condition=?",key).fetchone():continue
                    ids=engine.tokenize(prompt);body=dict(raw[1]["receipt"]["body"],prompt=ids)
                    if condition=="full":assert body==raw[1]["receipt"]["body"]
                    assert len(ids)+body["n_predict"]<=1024
                    wire=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
                    start=trial.stamp();response=infer(wire)
                    assert response["tokens_evaluated"]==len(ids) and response["prompt"]==prompt and not response["truncated"]
                    record=json.dumps(dict(prompt=prompt,body=body,response=response,wire_sha256=sha256(wire).hexdigest(),
                        included_source_lines=[i+1 for i in indices[condition]],original_raw=raw[0]),ensure_ascii=False).encode()
                    with db:db.execute("insert into observations values(?,?,?,?,?,?,?,?)",(*key,start,trial.stamp(),record,sha256(record).hexdigest()))
            assert db.execute("select count(*) from observations").fetchone()[0]==sum(len(r[6]) for r in cases)
    return immutable(end,dict(registration=method,raw=ref(rawfile),finished=trial.stamp()))


if __name__=="__main__":print(run(sys.argv[1:]==["register"]))
