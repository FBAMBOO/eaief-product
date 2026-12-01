"""Recalculate prospectively registered model and scalar endpoints on the sealed 018 package and previously published fixed panel."""
from base64 import b64decode
from collections import Counter,defaultdict
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import random
import re
import sys
from tempfile import gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,ref,checked,canonical,digest,save
from verify_system_q06_confirmation import vocabulary
from reference_dispatch import requirements

def verify():
    d=OUT.parent/"evaluation/q06-release-018"
    reg,start,commit,report,questions,answers=[ref(d/n) for n in ("protocol.json","start.json","committed-output.json","result.json","questions.json","answers.json")]
    p,s,c,r,panel,gold=[read(checked(f)) for f in (reg,start,commit,report,questions,answers)]
    assert r["protocol"]==s["protocol"]==reg and r["outputs"]==commit and p["registered_at"]<=s["at"]<=c["at"]<=r["finished"]
    assert p["answer_sha256"]==answers["sha256"] and p["question_sha256"]==questions["sha256"]
    assert all(checked(v)==d/k for k,v in c["files"].items())
    assert p["candidate"]==read(OUT/"installed-reference-018.json")["candidate"]
    for regdep in ("environment","generator","model_runner","register_runner","driver","delta"):
        checked(p[regdep])
    with ZipFile(checked(p["candidate"])) as z:
        index=json.loads(z.read("inventory.json"))
        for src in read(d/"product-imports.json").values():
            src=src.replace(chr(92),"/");assert digest(z.read(src))==index[src]
    cases={k["case"]:k for k in panel}
    parent=read(checked(p["parent"]))
    assert p["question_sha256"]==parent["question_sha256"] and p["answer_sha256"]==parent["answer_sha256"]
    family=defaultdict(list);atoms={};source={};derived={}
    for key,item in cases.items():
        req=item["req"]
        hard=[x for x in item["snap"]["items"] if x["kind"] in req["required"] and x["scope"]==req["scope"] and x["tenant"]==req["tenant"] and x["approved"]
              and x["valid_from"]<=req["as_of"]<x["valid_until"] and x["known"]<=req["as_of"]]
        assert {x["kind"] for x in hard}==set(req["required"]) and len(hard)==2
        val,=[x for x in hard if x["kind"]=="value"]; source[key]=val; field=p["fields"][item["family"]]
        number=re.fullmatch("The "+re.escape(field)+r" is (\d+) "+re.escape(item["unit"])+" for "+re.escape(req["scope"])+r"\.",val["text"])[1]
        derived[key]="ABC"[item["options"].index(int(number))]
        atoms[key]=[v for a in hard for v in (a["root"],a["text"],a["unit"])]
        family[item["family"]].append(key)
    assert len(cases)==48 and derived==gold and len(family)==6 and all(len(v)==8 for v in family.values())
    weights=Path(gettempdir())/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
    with weights.open("rb") as blob:
        assert file_digest(blob,"sha256").hexdigest()==p["model_sha256"]
    vocab=vocabulary(weights);controls=p["controls"]
    def rows(k):
        return [json.loads(v) for v in gzip.decompress(checked(c["files"][k+".jsonl.gz"]).read_bytes()).splitlines()]
    native=defaultdict(list)
    for x in rows("native-responses"):
        native[x["request"],digest(json.dumps(x["response"],sort_keys=True).encode())].append(x["response"])
    preds={(x["case"],x["arm"]):x for x in rows("predictions")};results={};tokens=Counter();losses={};wire=rows("receiver")
    for row in wire:
        key,arm=row["case"],row["arm"];pair=key,arm;pred=preds[pair]
        body=b64decode(row["body_b64"],validate=True);assert digest(body)==row["sha256"]==pred["body_sha256"]
        packet=json.loads(body); ids=packet["prompt"]
        text="".join(vocab[i] for i in ids).replace("Ġ"," ").replace("Ċ","\n")
        assert all(v in text for v in atoms[key]) and p["configuration"] in text and pred["hard_atoms"]==2
        reply=native[row["sha256"],row["model_response_sha256"]].pop()
        assert len(ids)==pred["input_tokens"] and len(ids)+packet["n_predict"]<=controls["per_call_context_tokens"]
        assert reply["tokens_predicted"]==pred["output_tokens"]<=packet["n_predict"]==controls["per_call_output_tokens"]
        assert pair not in results and pred["answer"]==reply["content"].strip() and pred["elapsed"]>=0
        assert pred["cost_minor_units"] is None
        results[pair]=reply["content"].strip();tokens[arm]+=len(ids)
    expected={(k,a) for k in cases for a in controls["arms"]}
    assert len(wire)==len(expected)==144 and set(results)==set(preds)==expected and not any(native.values())
    denials=rows("denials");assert len({(x["case"],x["control"]) for x in denials})==len(denials)==24 and all(x["refused"] and x["sends"]==0 for x in denials)
    metric={}
    for arm in controls["arms"]:
        scores={f:sum(results[k,arm]==gold[k] for k in ks) for f,ks in sorted(family.items())}
        diffs={f:(scores[f]-sum(results[k,"full"]==gold[k] for k in ks))/len(ks) for f,ks in sorted(family.items())}
        rng=random.Random(controls["paired_seed"])
        draws=sorted(sum(rng.choices(list(diffs.values()),k=6))/6 for n in range(controls["paired_draws"]))
        ci=[draws[249],draws[9749]];saving=1-tokens[arm]/tokens["full"]
        check=r["raw_metrics"]["metrics"][arm]
        assert (scores,ci,saving,dict(diffs),tokens[arm])==(check["family_correct"],check["paired_95"],check["input_reduction"],check["family_paired_deltas"],check["input_tokens"])
        passing=ci[0]>=controls["comparative_margin"] and min(diffs.values())>=controls["stratum_minimum_delta"] and saving>=controls["input_token_saving"]
        if arm!="full": assert passing and r["by_arm"][arm]["pass_all"]
        losses[arm]=[key for key in sorted(cases) if results[key,arm]!=gold[key]]
        metric[arm]=dict(correct=sum(scores.values()),total=48,per_family=scores,paired_ci=ci,min_family_delta=min(diffs.values()),input_saving=saving,input_tokens=tokens[arm])
    native_reg=read(checked(c["files"]["raw.json"]));scalar=set()
    for v in native_reg["records"]:
        key,arm=v["case"],v["arm"]; pair=key,arm;item=cases[key];value=item["options"]["ABC".index(gold[key])]
        actual=v["actual"];src=source[key]
        matching,=[x for x in v["candidate_inputs"] if x["kind"]==src["kind"] and x["root"]==src["root"] and x["text"]==src["text"]]
        assert actual==dict(state="cited",value=str(value),field=p["fields"][item["family"]],unit=item["unit"],context=v["semantic_sha256"],witnesses=[dict(source=matching["source_ref"],evidence=matching["evidence_ref"])])
        assert pair not in scalar;scalar.add(pair)
    assert scalar==expected
    neg=native_reg["negative"]
    assert len(neg)==15 and {(v["case"],v["arm"]) for v in neg}=={("negative-"+n,a) for n in ("qualified","conflict","missing","wrong_unit","wrong_field") for a in controls["arms"]}
    assert all(v["actual"]["state"]=="unresolved" and "value" not in v["actual"] for v in neg) and native_reg["model_requests"]==0
    nodes={}
    def passed(node,summary):
        criteria={"bound_acceptance":summary,"population":"018, 48 previously published fixed synthetic questions, 6 equally represented domains. Public benchmark keys added: 0."}
        formal=next(x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"] if x["id"]==node)
        return dict(status="PASS",criteria=criteria,criterion_sha256=canonical(formal),
                    requirements={k:dict(status="PASS",finding=summary,evidence=commit) for k in requirements(formal)})
    model_fact="Each of the two prospectively fixed compact strategies preserved all 2 required atoms in each actual request, scored 41/48 vs 37/48 full, paired CI [0,+0.16667], minimum stratum delta 0, 39.99% fewer input tokens. All 144 authorized requests delivered within 1024/2; 24/24 forbidden requests declined with zero sends. Submitted tokens, observed outputs, timings and external fee basis are recorded."
    nodes["W06-T03"]=passed("W06-T03",model_fact)
    nodes["W12-H01"]=passed("W12-H01",model_fact+" Independent gold derived for every case and exact case-level incorrect answers retained as unit-loss observations; all deterministic calls met their separate standards. Same fixed regression set as 016-r2.")
    qualifications={"relative_model":model_fact,"fixed_scalar_gold":"144/144 observed scalar/field/unit/context/witness tuples matched their independently derived gold and 15/15 refusal controls returned no value, 0 model calls.",
        "authorization_scope":"A general model required to produce every deterministic reference answer still makes 7/48 errors in either compact arm. Only the separately typed program achieves absolute gold; qualification of a broader whole-business model is unproven."}
    for key in ("TRIAL-I-EVALUATION","QUAL-I-EVALUATION"):
        nodes[key]=dict(status="PARTIAL",criteria=qualifications)
    return save("joint-018",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=report,
            recalculator=ref(Path(__file__).resolve()),nodes=nodes,metrics=metric,model_incorrect_keys=losses,new_public_business_keys=0,
            run_binding=dict(candidate=p["candidate"],dataset=questions,runner=p["driver"],raw=[*c["files"].values(),answers,commit,ref(d/"product-imports.json"),p["parent"]],
                registered_at=p["registered_at"],started_at=s["at"],ended_at=r["finished"],window_sources=[reg,start,commit,report],
                isolation="Exact installed package, isolated local GGUF and native recipient; previously published synthetic questions, bounded loopback model and register path.",data_origin="SYNTHETIC")))
if __name__=="__main__":
    print(verify())
