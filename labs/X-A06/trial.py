"""Replay precommitted X-A06 synthetic fixture variants using the exact G1 interpreter."""
import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
from zipfile import ZipFile

def load(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def main(root,runtime,output):
    if sys.version_info[:3]!=(3,14,10) or not sys.flags.isolated or sys.flags.optimize:
        raise RuntimeError("Use signed embeddable Python -I -B")
    def offline(event,args):
        if event.startswith(("socket.","subprocess.","os.spawn","os.system","os.startfile")):
            raise PermissionError(event)
    sys.addaudithook(offline)
    sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    assert sha(runtime)=="90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
    with ZipFile(runtime) as z:
        home=Path(sys.executable).parent
        names=set(z.namelist())
        assert names=={p.relative_to(home).as_posix() for p in home.rglob('*') if p.is_file()}
        assert all(z.read(name)==(home/name).read_bytes() for name in names)
    protocol=Path(__file__).with_name("protocol.json")
    adapter=Path(__file__).with_name("adapter.py")
    specs=json.loads(protocol.read_bytes())
    for key,pin in specs['source_pins'].items():
        assert sha(root/key)==pin
    subject=json.loads((root/'E3/governance/G1/G1-subject.json').read_bytes())
    for key,pin in subject["bindings"].items():
        p=root/key if key.startswith("E1/") else root/'E2'/key
        assert sha(p)==pin
    engine=load("sealed",root/'E2/reasoning/candidate.py').discover
    evaluate=load("adapter",adapter).evaluate
    profiles=json.loads((root/'F11/contracts/requirement_profiles.json').read_bytes())
    inputs=json.loads((root/'E2/review/reasoning/inputs.json').read_bytes())
    gold=json.loads((root/'E2/review/reasoning/gold.json').read_bytes())
    mixed=json.loads((root/'E3/governance/G1/mixed.json').read_bytes())["cases"]
    output.mkdir(exist_ok=False,parents=True)
    records=[]
    def add(key,expected,actual,**details):
        records.append(dict(key=key,expected=expected,actual=actual,passed=expected==actual,**details))
    for item,ref in zip(inputs,gold,strict=True):
        query=dict(item);key=query.pop("key"); expected=dict(ref); assert expected.pop("key")==key
        expected = {field:expected[field] for field in ("required","disposition","supporting_fact_ids")}
        for order in ("original","reversed"):
            if order=="reversed":
                for field in ("facts","rules","catalog"):query[field]=list(reversed(query[field]))
            add(key+"/"+order,expected,engine(**query))
    for i,m in enumerate(mixed):
        add("mixed/"+str(i),m["expected"],engine("issue","s",m["rules"],m["facts"],[]))
    for profile in profiles:
        key=profile["profile_id"]
        atoms=[dict(id=a["id"],requires=[a["id"]],condition=a["condition"],depends=a["dependencies"]) for a in profile["obligations"]]
        ctx={a["condition"]["path"]:a["condition"]["value"] for a in atoms if a["condition"]["op"]=="eq"}
        facts=[dict(id="obs/"+a["id"],predicate=a["id"],status="true",verified=True) for a in atoms]
        template={"profile":key,"tenant":"alpha","revision":2,"from":50,"until":150,"active":True,
                  "context":ctx,"atoms":atoms,"facts":facts}
        for variant,expect in (specs["gold"]["variants"] | {"mapped_other":"mapping_conflict","unknown_active":"inactive"}).items():
            frame=copy.deepcopy(template)
            locator="synthetic";tenant="alpha";revision=2;now=100;deadline=120;budget=20
            if variant=="mapped_other":frame["atoms"][0]["requires"]=["unrelated"]
            if variant=="unknown_active":frame["active"]=None
            if variant=="missing_evidence":frame["facts"].pop(0)
            if variant=="disproven":frame["facts"][0]["status"]="false"
            if variant=="unknown":frame["facts"][0]["status"]="unknown"
            if variant=="conflict":frame["facts"].append(dict(frame["facts"][0],id="contradiction",status="false"))
            if variant=="empty_hard":frame["atoms"][0]["requires"]=[]
            if variant=="unknown_source":locator="unregistered"
            if variant=="wrong_tenant":tenant="beta"
            if variant=="revoked":frame["active"]=False
            if variant=="wrong_version":revision=1
            if variant=="expired":now=150
            if variant=="inverted_interval":frame["until"]=49
            if variant=="cycle":frame["atoms"][0]["depends"]=[atoms[0]["id"]]
            if variant=="missing_atom":frame["atoms"].pop()
            if variant=="unverified_fact":frame["facts"][0]["verified"]=False
            if variant=="unknown_condition":frame["atoms"][0]["condition"]={"op":"eq","path":"unprovided","value":True}
            if variant in ("budget","delay"):
                frame["atoms"][1]["depends"]=[atoms[0]["id"]]
                if variant=="budget":budget=1
                else:deadline=101
            if variant=="reordered":
                frame["atoms"].reverse();frame["facts"].reverse()
            observed=[]
            def monitored(*args):
                observed.append(args[2][0]["requires"])
                return engine(*args)
            t=time.perf_counter_ns()
            result=evaluate({"synthetic":frame},locator,tenant,revision,profile,now,deadline,budget,monitored)
            ms=(time.perf_counter_ns()-t)/1e6
            expected_calls=1 if expect in ("established","insufficient","disproven") else 0
            add(key+"/"+variant,{"decision":expect,"calls":expected_calls,"within_budget":True},
                {"decision":result["decision"],"calls":len(observed),"within_budget":result["rounds"]<=budget},
                rounds=result["rounds"],duration_ms=ms)
            if observed:
                add(key+"/"+variant+"/mapping",sorted(profile["baseline_required_ids"]),sorted(observed[0]))
    (output/"rows.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in records),encoding="utf8")
    (output/"summary.json").write_text(json.dumps(dict(rows=len(records),passed=sum(r["passed"] for r in records),
        failed=[r["key"] for r in records if not r["passed"]],profiles=len(profiles),cases=len(inputs),mixed=len(mixed),
        subject={p.name:sha(p) for p in (Path(__file__),adapter,protocol)},runtime=sha(runtime),external_discovery=None,
        business_release=None,formal_AC=None,review="pending"),indent=2),encoding="utf8")
    if not all(r["passed"] for r in records):raise ValueError("See rows")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("root","runtime","output"):p.add_argument(name,type=Path)
    main(**vars(p.parse_args()))
