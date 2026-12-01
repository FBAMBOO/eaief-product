"""Run an input-only blind panel through the adopted source rule engine and fixed-duty evaluator."""
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
COMPONENTS={
    "candidate":"268ad2e3eef53338f1ade573702efdb29f64e562f470e288ed21ec30ddaaa45f",
    "discovery":"71454e084682040b660a2e3f486c0c7d990fe1b3d928b95b92da32b1b909ed47",
    "obligations":"30695e882cfa942d727dde1a85602fa13c59a525d8fabb52df84ea15a58b7f7b",
}
CASE_FIELDS={"case_id","profile","action","jurisdiction","first_rules","supplemental_rules","facts","catalog","given_rules"}


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path,name):
    if pin(path)!=COMPONENTS[name]:
        raise ValueError("candidate component differs: "+name)
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod
    spec.loader.exec_module(mod)
    return mod


def components(verified):
    protocol=ROOT/"experiments/W05"
    load(protocol/"obligations.py","obligations")
    diagnostic=load(protocol/"discovery.py","discovery")
    engine=load(verified/"E2/reasoning/candidate.py","candidate")
    return engine,diagnostic


def observe(c,engine,diagnostic):
    if not CASE_FIELDS<=c.keys():
        raise ValueError("incomplete normalized case")
    if any(k in c for k in ("expected","gold","expected_first","expected_final","expected_given")):
        raise ValueError("expected answers supplied to observation port")
    args=(c["action"],c["jurisdiction"])
    result=diagnostic.discover_rounds(engine.discover,*args,c["first_rules"],c["supplemental_rules"],c["facts"],c["catalog"])
    given=engine.discover(*args,c["given_rules"],c["facts"],c["catalog"])
    result.update(case_id=c["case_id"],profile=c["profile"],given=given)
    result["diagnostics"]["given"]=diagnostic.diagnose(given,c["given_rules"],c["facts"],c["catalog"])
    return result


def parse_cases(raw):
    try:
        value=json.loads(raw)
    except json.JSONDecodeError:
        value=[json.loads(line) for line in raw.splitlines() if line.strip()]
    if isinstance(value,dict):
        value=value["cases"]
    if not isinstance(value,list):
        raise ValueError("invalid case collection")
    return value


def write_json(path,value):
    path.write_text(json.dumps(value,sort_keys=True,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


def run(verified,commitment,input_file,out):
    sealed=json.loads(commitment.read_bytes())
    if pin(input_file)!=sealed["commitments"]["inputs"]["sha256"]:
        raise ValueError("panel differs from preregistration")
    engine,diagnostic=components(verified)
    cases=parse_cases(input_file.read_bytes())
    ids=[c["case_id"] for c in cases]
    if not all(isinstance(x,str) and x for x in ids) or len(ids)!=len(set(ids)) or len(ids)!=sealed["cases"]:
        raise ValueError("panel identity or size mismatch")
    results=[observe(c,engine,diagnostic) for c in cases]
    out.mkdir(parents=True,exist_ok=False)
    observed=out/"observations.json"
    write_json(observed,results)
    receipt=dict(input_sha256=pin(input_file),commitment_sha256=pin(commitment),runner_sha256=pin(Path(__file__)),
                 components=COMPONENTS,rows=len(results),families=dict(Counter(c["profile"] for c in cases)),
                 output_sha256=pin(observed))
    write_json(out/"receipt.json",receipt)
    print(len(results),pin(observed))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))

