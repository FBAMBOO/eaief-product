"""Independent oracle for the isolated registered-quantity candidate and all refusal fixtures."""
from collections import Counter
from pathlib import Path
import re
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, digest, ref, read, checked, save

def verify():
    folder=OUT.parent/"evaluation/register-quantity"
    plan=read(folder/"protocol.json");runtime=read(folder/"runtime.json");result=read(folder/"result.json")
    candidate=checked(plan["candidate"]);parent=checked(plan["parent"])
    with ZipFile(candidate) as z, ZipFile(parent) as old:
        change={n for n in set(z.namelist())|set(old.namelist()) if n not in old.namelist() or n not in z.namelist() or z.read(n)!=old.read(n)}
        assert change=={"inventory.json","src/eaief/context/quantity.py"}
    snap=read(folder/"committed-output.json");raw=read(checked(snap["raw"]));assert snap["raw"]==result["raw"]
    assert plan["registered_at"]<=raw["start"]<=runtime["registered_at"]<=raw["end"]<=snap["at"]<=result["finished"]
    questions=read(folder/"questions.json");oracle=read(folder/"answers.json")
    assert ref(folder/"questions.json")["sha256"]==plan["input_sha256"] and ref(folder/"answers.json")["sha256"]==plan["fixed_gold_sha256"]
    inputs={row["case"]:row for row in questions};keys={(k,a) for k in inputs for a in plan["arms"]}
    assert len(inputs)==48 and len(raw["records"])==len(keys)==144 and {(r["case"],r["arm"]) for r in raw["records"]}==keys
    families=Counter()
    for r in raw["records"]:
        c=inputs[r["case"]];q=c["req"];field=plan["fields"][c["family"]]
        valid=[i for i in c["snap"]["items"] if i["kind"]=="value" and i["approved"] and i["tenant"]==q["tenant"] and i["scope"]==q["scope"] and i["known"]<=q["as_of"] and i["valid_from"]<=q["as_of"]<i["valid_until"]]
        original,=valid
        expected=re.fullmatch("The "+re.escape(field)+r" is (\d+) "+re.escape(c["unit"])+" for "+re.escape(q["scope"])+r"\.",original["text"])[1]
        a=r["actual"];assert (a["value"],a["field"],a["unit"],a["state"])==(expected,field,c["unit"],"cited")
        assert c["options"]["ABC".index(oracle[c["case"]])]==int(expected)
        assert a["context"]==r["semantic_sha256"] and r["reference"]["id"]==r["case"]+"/"+r["arm"]
        data,=[i for i in r["candidate_inputs"] if i["kind"]=="value" and i["text"]==original["text"] and i["root"]==original["root"]]
        assert a["witnesses"]==[{"source":data["source_ref"],"evidence":data["evidence_ref"]}]
        families[c["family"]]+=1
    assert set(families.values())=={24}
    negatives=raw["negative"]
    assert {(r["case"],r["arm"]) for r in negatives}=={("negative-"+k,a) for k in ("qualified","conflict","missing","wrong_unit","wrong_field") for a in plan["arms"]}
    assert len(negatives)==15 and all(r["actual"]["state"]=="unresolved" and "value" not in r["actual"] for r in negatives)
    assert raw["model_requests"]==0
    criteria={"timing":"The recorded overall interval includes the initial bootstrap and its documented runtime amendment. The successful retry has no separate launch timestamp.", "fixed_gold":"48 source values were independently derived from authorized dated statements; all 144 arm-level responses matched the quantities, units, fields, source/evidence references and sealed gold.",
        "negative":"15/15 qualified, conflicting, missing, wrong-unit and wrong-field fixture calls returned unresolved without an invented value; 0 model requests.",
        "scope":"Exact numeric register statements on the bound derived candidate only. This route does not exercise the model, the full evaluation interface, the public 24-task workload or its noninferiority and cost comparison."}
    return save("quantity",dict(revision=plan["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=ref(folder/"protocol.json"),execution=ref(folder/"result.json"),recalculator=ref(Path(__file__).resolve()),
        nodes={k:{"status":"PARTIAL","criteria":criteria} for k in ("TRIAL-I-EVALUATION","QUAL-I-EVALUATION","W12-H01")},
        run_binding=dict(candidate=plan["candidate"],dataset=ref(folder/"questions.json"),runner=runtime["driver"],raw=[snap["raw"],ref(folder/"answers.json"),plan["delta"]],
        registered_at=plan["registered_at"],started_at=raw["start"],ended_at=result["finished"],window_sources=[ref(folder/n) for n in ("runtime.json","start.json","committed-output.json","result.json")],
        isolation=plan["environment"],data_origin="SYNTHETIC")))
if __name__=="__main__":
    print(verify())
