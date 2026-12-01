"""Independently score the 7B research object, rechecking the frozen labels, native wire and resource receipts."""
from collections import Counter
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_original_quality_025 import load,score
from verify_system_policy_seal import wire
from verify_system_retrieval_gate_031 import ARM,SEEDS,MODES,interval
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/model-capability"


def verify():
    end_file=AREA/"gate/end.json"
    end=read(end_file)
    plan=read(checked(end["registration"]))
    descriptor=read(checked(plan["descriptor"]))
    supply=read(checked(plan["weight_supply"]))
    source=read(checked(supply["source"]))
    dispatch=ref(OUT.parent/"dispatch/ledger-8c73be6e0fa6044e204fb22511ef43748e28f539163deb51ec0dcadc6d4c5eb0.json")
    allowed=read(checked(dispatch))["nodes"]
    for kind in ("MODEL","EVALUATION"):
        entry=allowed["ENTRY-I-"+kind]
        assert entry["state"]=="AUTO_ADMITTED" and entry["level"]=="I_TEST_PERMISSION" and entry["requires_run_registration"]
    historical=ref(OUT.parent/"remediation-035/review/overall-gate.json")
    diagnosis=ref(OUT.parent/"remediation-031/diagnosis/independent.json")
    previous=read(checked(historical))
    old=read(checked(previous["sealed"]))
    assert plan["candidate"]==end["candidate"]==previous["candidate"] and plan["parent_protocol"]==old["registration"]
    assert plan["previous_gate"]==previous["sealed"] and plan["sources"]==read(checked(old["registration"]))["sources"]
    assert plan["registered_license"]==supply["license"]==source["license"]=="Apache-2.0"
    assert descriptor["source"]==plan["weight_supply"] and descriptor["adapter"]==plan["driver"] and descriptor["parallel_receivers"]==1
    for name in ("driver","source_builder","source_execution","native_driver","weight_supply","descriptor"):
        checked(plan[name])
    model=Path(supply["cached"]);h=descriptor["assets"]["weights"]
    with model.open("rb") as f:
        assert file_digest(f,"sha256").hexdigest()==plan["research_model_sha256"]==supply["sha256"]==source["sha256"]==h
    assert model.stat().st_size==descriptor["bytes"]==source["bytes"] and previous["model_sha256"]!=h
    docs={name:checked(obj["local"]) for name,obj in source["manifests"].items()}
    hf=read(docs["hf-manifest.json"]);ms=read(docs["ms-manifest.json"])
    f1=next(x for x in hf["siblings"] if x["rfilename"]==model.name)
    f2=next(x for x in ms["Data"]["Files"] if x["Name"]==model.name)
    assert hf["id"]==source["repo"] and hf["cardData"]["license"]=="apache-2.0" and ms["Success"]
    assert hf["sha"] in source["manifests"]["hf-manifest.json"]["url"]
    transfer=read(checked(supply["transfer"]))
    assert transfer["bytes"]==model.stat().st_size and transfer["sha256"]==h and transfer["url"] in source["download_urls"]
    assert transfer["start"]<=transfer["end"]<=supply["verified_at"]<=plan["registered_at"]
    checked(supply["program"]);checked(source["permission"])
    assert f1["lfs"]["sha256"]==f2["Sha256"]==h and f1["size"]==f2["Size"]==source["bytes"]
    license_bytes=docs["hf-license.txt"].read_bytes()
    assert b"Apache License" in license_bytes and license_bytes==docs["ms-license.txt"].read_bytes()
    published_license=next(x for x in ms["Data"]["Files"] if x["Name"]=="LICENSE")
    assert digest(license_bytes)==published_license["Sha256"]
    vocab=vocabulary(model)
    @lru_cache(maxsize=512)
    def native_ids(prompt):
        out=subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],input=prompt.encode(),capture_output=True,check=True)
        return json.loads(out.stdout)
    probe=ref(AREA/"gate/resource-observation.json")
    observation=read(checked(probe));process=observation["observed"]
    checked(observation["program"])
    assert observation["original_registration"]==end["registration"] and observation["descriptor"]==plan["descriptor"]
    flags=process["flags"]
    assert process["executable"]=="llama-server.exe" and Path(process["weight_path"]).samefile(model)
    assert flags["--host"]=="127.0.0.1" and flags["-np"]=="1" and flags["-c"]=="1025"
    assert int(flags["-t"])==int(flags["-tb"])==descriptor["cpu_threads"]
    assert process["listeners"]==[dict(host="127.0.0.1",port=int(flags["--port"]))] and process["rss"]>0
    matched_probe=False
    regimes={};resources=[];windows=[];answer_lengths={}
    for mode in MODES:
        parameters=read(checked(plan["sources"][mode]["parent"]))
        assert "10000 bootstrap repetitions seeded 9246" in parameters["rule"] and "at least -0.05" in parameters["rule"]
        assert parameters["cost_ceiling"]==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        tasks=sorted(read(checked(parameters["population"]))["task_ids"])
        expected=read(checked(parameters["preexisting_key"]))
        standard={t["id"]:t["expected"] for t in read(checked(parameters["standard"]))["tasks"]}
        cells=load(end["regimes"][mode]["rows"]);anchors=load(old["regimes"][mode]["rows"])
        assert len(tasks)==24 and set(cells)==set(anchors)=={(t,a,s) for t in tasks for a in ARM for s in SEEDS}
        assert [p["sha256"] for p in end["regimes"][mode]["sources"]]==[p["sha256"] for p in old["regimes"][mode]["sources"]]
        metrics=Counter();scores=Counter();points={};keys=[]
        resource_spans=[]
        for p in sorted((AREA/"gate"/mode).glob("resources-*.json")):
            resource=read(p);before,after=resource["before"],resource["after"]
            assert before["ProcessId"]==after["ProcessId"] and resource["model"]==h and resource["cpu_threads"]==descriptor["cpu_threads"]==8
            assert resource["cpu_seconds"]==sum(after[k]-before[k] for k in ("UserModeTime","KernelModeTime"))/1e7>=0
            assert resource["peak_working_set_bytes"]==after["PeakWorkingSetSize"]*1024>0
            resource_spans.append((resource["started"],resource["finished"]))
            resources.append(ref(p))
            if before["ProcessId"]==process["pid"] and resource["started"]<=observation["captured_at"]<=resource["finished"]:
                matched_probe=True
        assert resource_spans
        windows.extend(resource_spans)
        for key,(hash_,r,start,finish) in sorted(cells.items()):
            task,arm,seed=key;prompt=r["prompt"];a=anchors[key][1]
            assert plan["registered_at"]<=start<=finish<=end["finished"]
            assert any(begin<=start<=finish<=last for begin,last in resource_spans)
            for field in ("evidence","options","source_pins","operations","source_length","prompt","parent_raw_sha256"):
                assert r[field]==a[field]
            target=expected[task][str(seed)]
            if arm=="baseline":
                lengths=[len(option) for option in r["options"]]
                n=lengths["ABC".index(target)]
                shape="unique_longest" if n==max(lengths) and lengths.count(n)==1 else "unique_shortest" if n==min(lengths) and lengths.count(n)==1 else "middle_or_tie"
                assert answer_lengths.setdefault(task,shape)==shape
            assert r["options"]["ABC".index(target)]==standard[task]
            ids=native_ids(prompt)
            assert decode(ids,vocab)==prompt.encode() and len(ids)==r["submitted_tokens"]
            letter,correct,used,emitted=score(r,key,target)
            if r["receipt"]:
                body=r["receipt"]["body"];observed=r["delivery"]["response"];control=a["receipt"]["body"]
                assert body["prompt"]==ids and {k:v for k,v in body.items() if k!="prompt"}=={k:v for k,v in control.items() if k!="prompt"}
                assert Path(observed["model"]).samefile(model) and observed["prompt"]==prompt
                metrics.update(eos=int(observed["stop_type"]=="eos"),truncated=int(observed["truncated"]))
            points[key]=int(correct);scores[arm]+=int(correct)
            metrics.update(sent=int(letter is not None),refused=int(letter is None),input_tokens=used,output_tokens=emitted)
            keys.append(dict(task=task,arm=arm,seed=seed,raw=hash_,parent=anchors[key][0],expected=target,actual=letter,correct=bool(correct),
                submitted_tokens=len(ids),native_ids_sha256=digest(wire(ids))))
        paired=Counter();lost=[];gained=[]
        for task in tasks:
            for seed in SEEDS:
                f,b=(points[task,a,seed] for a in ("D_full","baseline"))
                outcome="both" if f and b else "gained" if f else "lost" if b else "neither"
                paired[outcome]+=1
                if f!=b:(gained if f else lost).append([task,seed])
        diffs=[sum(points[t,"D_full",s]-points[t,"baseline",s] for s in SEEDS)/3 for t in tasks]
        ci=interval(diffs)
        old_points={(r["task"],r["arm"],r["seed"]):r for r in previous["regimes"][mode]["keys"]}
        old_harms=[(t,s) for t in tasks for s in SEEDS if old_points[t,"baseline",s]["correct"] and not old_points[t,"D_full",s]["correct"]]
        starts=[(r["task"],r["seed"]) for r in read(checked(diagnosis))["discordant"] if r["mode"]==mode and r["result"]=="harm"]
        def outcomes(keys):
            return [dict(task=t,seed=s,full_correct=bool(points[t,"D_full",s]),baseline_correct=bool(points[t,"baseline",s])) for t,s in keys]
        regimes[mode]=dict(arm_scores=scores,per_arm=72,paired=paired,paired_accuracy_difference=sum(diffs)/24,
            paired_ci95=ci,noninferior=ci[0]>=-.05,harms=lost,gains=gained,native=metrics,evidence=end["regimes"][mode]["rows"],keys=keys,
            original_030_harms=outcomes(starts),prior_035_default_harms=outcomes(old_harms))
    assert matched_probe
    spans=sorted(windows)
    assert all(last<=next_first for (_,last),(next_first,_) in zip(spans,spans[1:]))
    return immutable(AREA/"review/overall-gate.json",dict(program=ref(Path(__file__).resolve()),candidate=end["candidate"],
        model_sha256=h,model=descriptor["model"],source=plan["weight_supply"],descriptor=plan["descriptor"],margin=-.05,
        raw=ref(end_file),registration=end["registration"],parent=historical,prior_scope_ledger=dispatch,original_harm_diagnosis=diagnosis,regimes=regimes,all_noninferior=all(r["noninferior"] for r in regimes.values()),
        frozen_gold_character_length_ranks=dict(counts=Counter(answer_lengths.values()),by_task=answer_lengths),
        resources=resources,operating_system_sample=probe,cpu_seconds=sum(read(checked(r))["cpu_seconds"] for r in resources),max_peak_working_bytes=max(read(checked(r))["peak_working_set_bytes"] for r in resources),
        scope="Separate 035/7B isolated research profile. The deployed default and original 0.5B registration keep their own identities."))


if __name__=="__main__":
    print(verify())
