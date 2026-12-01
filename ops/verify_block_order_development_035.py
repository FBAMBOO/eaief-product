"""Independently recover all development answers, block contents, native tokens and selection criteria."""
from collections import Counter,defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_literal_layout_capacity_033 as census
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import ref,read,checked
from verify_system_root_causes_025 import immutable

AREA=census.BASE.parent/"remediation-034/block-order-development"
MODEL=census.MODEL
ARMS=("ordinary","swap","no_retrieval")
FIELDS={"exhibit":"finish","route":"terminus","archive":"medium","sound":"mode","garden":"medium","parcel":"seal"}


def recover(name,source):
    """Read the current or released field from the underlying record, independently of any model output."""
    key=source["id"];parts=key.split("-")
    if name=="current":
        doc=source["document"];domain=parts[1];state=int(parts[2]);rotation=int(parts[3])
        line=doc["text"].splitlines()[-1];start=line.index("{");obj=json.loads(line[start:])
        assert obj.pop("current") is True and len(obj)==1
        value=next(iter(obj.values()));letter="ABC"[source["options"].index(value)]
        assert source["gold"]==letter
    else:
        doc=source["doc"];domain=source["domain"];state=source["state"];rotation=int(parts[-1])
        line=doc["text"].splitlines()[-1];obj=json.loads(line.removeprefix("Register "))
        released=obj["released"];value=released.get(FIELDS[domain],"The released record does not specify the requested field.")
        assert (state==2)==(FIELDS[domain] not in released) and value==source["expected"]
        letter="ABC"[source["options"].index(value)]
    return domain,state,rotation,letter,doc


def verify():
    end_path=AREA/"end.json";end=read(end_path);plan=read(checked(end["registration"]))
    assert checked(plan["driver"]) and plan["candidate"]==ref(census.BASE.parent/"release-034/candidate/EAIEF-REF.zip")
    public={e["id"]:e for e in read(checked(plan["public"]))};truth={};body={}
    with ZipFile(checked(plan["candidate"])) as archive:
        helper={};member="src/eaief/context/framed_choice.py";exec(compile(archive.read(member),member,"exec"),helper)
        member="src/eaief/context/choices.py";raw=archive.read(member)
        import types
        # Load the sealed pair without importing the worktree product.
        namespace="sealed_order_035"
        package=types.ModuleType(namespace);package.__path__=[];sys.modules[namespace]=package
        frame=types.ModuleType(namespace+".framed_choice");frame.__dict__.update(helper);sys.modules[frame.__name__]=frame
        renderer={"__package__":namespace}
        exec(compile(raw,member,"exec"),renderer)
    for name,ref_source in plan["sources"].items():
        for q in read(checked(ref_source)):
            identifier=sha256((name+"|"+q["id"]).encode()).hexdigest()[:24]
            domain,state,rotation,letter,doc=recover(name,q)
            assert public[identifier]==dict(id=identifier,doc=doc,question=q["question"],options=q["options"])
            truth[identifier]=name,domain,state,rotation,letter
            args=(q["question"],[census.wire(doc).decode()],q["options"]);ordinary=renderer["choice_prompt"](*args)
            prefix,original=ordinary.split("<|im_start|>user\n",1)
            qblock,rest=original.split("\nAuthorized records:\n",1);context,options=rest.rsplit("\nOptions:\n",1)
            assert qblock.startswith("Question:\n") and json.loads(qblock.split("\n",1)[1])==q["question"]
            baseline=renderer["choice_prompt"](q["question"],[census.wire(dict(doc,text="No retrieved records.")).decode()],q["options"])
            assert baseline.split("<|im_start|>user\n",1)[1].startswith("Authorized records:\n")
            body[identifier]=dict(ordinary=ordinary,
                swap=prefix+"<|im_start|>user\nAuthorized records:\n"+context+"\n"+qblock+"\nOptions:\n"+options,
                no_retrieval=baseline)
    assert len(public)==len(truth)==90
    points={};totals=defaultdict(Counter);native=Counter();vocab=vocabulary(MODEL)
    for pin in end["native"]:
        obs=read(checked(pin));key=obs["id"];arm=obs["arm"];prompt=body[key][arm];actual=obs["response"]
        assert obs["prompt"]==prompt and plan["registered_at"]<=obs["started"]<=obs["finished"]<=end["finished"]
        _,_,n,_,z=census.measure((key,prompt,"literal"));ids=json.loads(census.zlib.decompress(z))
        assert decode(ids,vocab)==prompt.encode()
        assert obs["body"]==dict(prompt=ids,n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        assert actual["prompt"]==prompt and actual["tokens_evaluated"]==n and n+2<=1024
        assert Path(actual["model"]).samefile(MODEL) and 0<actual["tokens_predicted"]<=2
        dataset,d,state,r,expected=truth[key]
        assert (dataset,d,state,r,arm) not in points and actual["content"].strip() in ("A","B","C")
        ok=actual["content"].strip()==expected and not actual["truncated"]
        points[dataset,d,state,r,arm]=int(ok);totals[dataset][arm]+=int(ok);native[arm]+=1
    assert dict(native)==dict.fromkeys(ARMS,90) and len(points)==270
    pair_counts={};gains={};missing={}
    for dataset in plan["sources"]:
        domains=sorted({d for ds,d,_,_,_ in points if ds==dataset})
        assert len(domains)==6
        pair_counts[dataset]={arm:sum(points[dataset,d,0,r,arm]*points[dataset,d,1,r,arm] for d in domains for r in range(3)) for arm in ARMS}
        if dataset=="released":
            missing={arm:sum(points[dataset,d,2,r,arm] for d in domains for r in range(3)) for arm in ARMS}
        gains[dataset]=totals[dataset]["swap"]-totals[dataset]["ordinary"]
    criteria=dict(combined_strict_gain=sum(gains.values())>0,individual_sets_do_not_decline=min(gains.values())>=0,
        neither_counterfactual_set_declines=all(v["swap"]>=v["ordinary"] for v in pair_counts.values()))
    correction=ref(AREA/"pair-count-correction.json");erratum=read(checked(correction))
    assert erratum["registration"]==end["registration"] and erratum["enumerated_pairs"]==dict.fromkeys(plan["sources"],18)
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__)),native_seal=ref(end_path),registration=end["registration"],
        candidate=plan["candidate"],observations=len(points),dataset_scores=totals,differences=gains,opposite_state_double_correct=pair_counts,
        opposite_pairs_per_dataset=18,pair_count_correction=correction,
        missing_field_correct_of_18=missing,baseline_identity_checks=len(public),baseline_native_observations=native["no_retrieval"],
        both_sets_individually_improved=min(gains.values())>0,criteria=criteria,eligible_for_subsequent_candidate=all(criteria.values()),
        scope="Only the predeclared complete-block swap on two public development datasets. This empirical result cannot promote a formal build."))


if __name__=="__main__":print(verify())
