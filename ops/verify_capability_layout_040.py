"""Independently parse and grade the full 035/7B three-factor contrast against both real anchors."""
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest
from itertools import product
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_retrieval_envelope_033 import LEVELS,parse_treatment
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_original_quality_025 import load
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-040/layout"


def verify():
    end=read(AREA/"end.json");plan=read(checked(end["registration"]));subject=read(checked(plan["descriptor"]))
    primary=read(checked(plan["original"]));assert subject["candidate"]==plan["package"]==primary["candidate"]
    assert plan["scorer"]==ref(Path(__file__).resolve())
    checked(plan["design"]);checked(plan["program"])
    model=Path(read(checked(subject["source"]))["cached"])
    with model.open("rb") as stream:
        assert file_digest(stream,"sha256").hexdigest()==primary["model_sha256"]==subject["assets"]["weights"]
    vocab=vocabulary(model)
    @lru_cache(maxsize=100)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],
            input=prompt.encode(),check=True,capture_output=True).stdout)
    axes={"_".join(x):x for x in product(*LEVELS)}
    conditions=set(axes)|{"baseline_original","full_original"}
    assert conditions==set(plan["conditions"])
    cases=[]
    with closing(sqlite3.connect(checked(end["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        for mode,panel in primary["regimes"].items():
            source=load(panel["evidence"])
            marks={(v["task"],v["arm"],v["seed"]):v for v in panel["keys"]}
            for (task,arm,seed),mark in marks.items():
                if arm!="D_full":continue
                baseline=marks[task,"baseline",seed]
                if mark["correct"]==baseline["correct"]:continue
                base,full=(source[task,a,seed][1] for a in ("baseline","D_full"))
                question=json.loads(full["prompt"].split("Question:\n",1)[1].split("\nAuthorized records:",1)[0])
                answers={}
                for name,start,finish,b,h in db.execute("select condition,started,finished,raw,sha256 from cells where mode=? and task=? and seed=?",(mode,task,seed)):
                    assert plan["registered_at"]<=start<=finish<=end["finished"] and digest(b)==h
                    r=json.loads(b);prompt=r["prompt"];body=r["body"];response=r["response"]
                    assert digest(wire(body))==r["submitted_sha256"] and body==dict(full["receipt"]["body"],prompt=ids(prompt))
                    assert decode(body["prompt"],vocab)==response["prompt"].encode()==prompt.encode()
                    assert len(body["prompt"])==response["tokens_evaluated"] and len(body["prompt"])+body["n_predict"]<=1024
                    assert 0<response["tokens_predicted"]<=2 and not response["truncated"] and Path(response["model"]).samefile(model)
                    letter=response["content"].strip();assert letter in ("A","B","C")
                    if name in axes:
                        parse_treatment(prompt,axes[name],full["evidence"][0],question,full["options"],full["prompt"])
                    else:
                        anchor,grade=(base,baseline) if name=="baseline_original" else (full,mark)
                        assert prompt==anchor["prompt"] and body==anchor["receipt"]["body"] and letter==grade["actual"]
                    answers[name]=letter
                assert set(answers)==conditions and answers["full_original"]==answers["data_question_first_extended"]
                cases.append(dict(mode=mode,task=task,seed=seed,effect="gain" if mark["correct"] else "harm",gold=mark["expected"],letters=answers))
        assert db.execute("select count(*) from cells").fetchone()==(len(cases)*len(conditions),)
    assert {tuple(key) for key in plan["keys"]}=={(r["mode"],r["task"],r["seed"]) for r in cases}
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),registration=end["registration"],sealed=ref(AREA/"end.json"),
        raw=end["raw"],native_calls=len(cases)*len(conditions),cases=cases,
        scope="Selected natural discordances; causal comparisons conditional on these documents and full source attributes. No promotion credit."))


if __name__=="__main__":print(verify())
