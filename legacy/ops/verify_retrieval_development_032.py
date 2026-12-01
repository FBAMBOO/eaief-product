"""Recompute the development comparison from its sealed inputs, archives and native observations."""
from collections import Counter
from hashlib import file_digest
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_retrieval_budget_032 import unpack
from verify_system_reuse import checked,ref,read,OUT
from verify_system_overall_gate_030 import native_tokens,MODEL
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-032/development"
MEMBER="src/eaief/context/choices.py"


def verify():
    renderers={};archives={}
    for version in ("030","031","032"):
        file=OUT.parent/("release-"+version)/"candidate/EAIEF-REF.zip";archives[version]=ref(file)
        with ZipFile(file) as archive:
            scope={}
            exec(compile(archive.read(MEMBER),MEMBER,"exec"),scope)
            renderers[version]=scope["choice_prompt"]
    seal=read(AREA/"result.json");reg=read(checked(seal["registration"]))
    assert reg["candidate"]==archives["031"] and checked(reg["program"])
    questions=read(checked(reg["dataset"]));by_id={q["id"]:q for q in questions}
    assert len(questions)==len(by_id)==36
    with MODEL.open("rb") as model:
        assert file_digest(model,"sha256").hexdigest()==seal["model_sha256"]
    totals=Counter();outcomes={};facts={};byte_comparisons=0
    for pin in seal["observations"]:
        row=read(checked(pin));name=row["id"];template=row["template"]
        q=by_id[name];doc=q["document"]
        label,final=doc["text"].splitlines()[-1].split(" {",1)
        current=json.loads("{"+final)
        assert label and current.pop("current") is True
        [value]=current.values()
        active="ABC"[q["options"].index(value)]
        assert q["gold"]==active
        args=(q["question"],[json.dumps(doc,sort_keys=True,separators=(",",":"))],q["options"])
        version={"031":"031","proposed":"032"}[template]
        assert row["prompt"]==renderers[version](*args)
        if template=="proposed":
            assert unpack(row["prompt"])==doc
            for compact in (False,True):
                assert renderers["032"](*args,expand=False,compact=compact)==renderers["030"](*args,compact=compact)
                byte_comparisons+=1
        body=row["body"];response=row["response"];encoded=native_tokens(row["prompt"])
        assert body==dict(prompt=encoded,n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        assert reg["registered_at"]<=row["started"]<=row["ended"] and len(encoded)+2<=1024
        assert Path(response["model"]).samefile(MODEL) and response["tokens_evaluated"]==len(encoded)
        assert not response["truncated"] and 0<response["tokens_predicted"]<=2
        letter=response["content"].strip()
        assert letter in ("A","B","C") and (name,template) not in outcomes
        outcomes[name,template]=letter==active
        totals[template]+=int(letter==active)
        facts[name]=active
    transitions=Counter(str((outcomes[q,"031"],outcomes[q,"proposed"])) for q in by_id)
    assert len(outcomes)==72 and byte_comparisons==72
    assert totals==seal["totals"] and transitions==seal["transitions"] and (totals["proposed"]>totals["031"])==seal["eligible"]
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),
        parser=ref(Path(sys.modules[unpack.__module__].__file__)),execution=ref(AREA/"result.json"),registration=seal["registration"],
        archives=archives,actual_decisions=len(outcomes),facts_recovered=len(facts),lossless_legacy_encodings=byte_comparisons,
        exact_native_inputs=len(outcomes),totals=totals,transitions=transitions,development_criterion_met=seal["eligible"],
        scope="Development only. 36 matched examples across six domains with three option rotations per factual state."))


if __name__=="__main__":print(verify())
