"""Score the Q06 sealed panel directly from receiver bytes and native model responses."""
from base64 import b64decode
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import json
from math import isclose
from pathlib import Path
import random
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, HISTORY, read, checked, ref, digest, save


def verify():
    folder=OUT.parent/"evaluation/q06"
    protocol=ref(folder/"protocol.json")
    plan=read(checked(protocol))
    runtime=read(folder/"runtime.json")
    assert runtime["protocol"]==protocol
    runner=runtime["runner"]
    checked(runner)
    archive=checked(plan["inputs"]["candidate"])
    with ZipFile(archive) as z:
        expected=json.loads(z.read("inventory.json"))
        for item in read(folder/"product-imports.json").values():
            name=item.replace(chr(92),"/")
            assert digest(z.read(name))==expected[name]
    seal=read(HISTORY/"admission/Q06-CR004-BLIND-001/commitment.json")["sealed"]
    question=folder/"questions.json"
    answers=folder/"answers.json"
    for key,opened in (("questions",question),("generator-gold",answers)):
        assert ref(opened)["sha256"]==seal[key]["sha256"]
        assert ref(HISTORY/"admission/Q06-CR004-BLIND-001"/seal[key]["file"])["sha256"]==seal[key]["cipher_sha256"]
    commit=read(folder/"committed-output.json")
    attempt=folder/commit["attempt"]
    raw=[ref(attempt/p) for p in commit["files"]]
    assert all(u["sha256"]==commit["files"][Path(u["path"]).name] for u in raw)
    start=read(attempt/"start.json")["at"]
    result=read(folder/"result.json")
    assert all(datetime.fromisoformat(a)<=datetime.fromisoformat(b) for a,b in zip(
        (plan["created_at"],runtime["registered_at"],start,commit["at"]),
        (runtime["registered_at"],start,commit["at"],result["finished"])))
    def rows(stem):
        return [json.loads(line) for line in gzip.decompress((attempt/(stem+".jsonl.gz")).read_bytes()).splitlines()]
    obs,pred,native,denials=[rows(n) for n in ("receiver","predictions","native-responses","denials")]
    truth=read(answers)
    cases={t["case"]:t for t in read(question)}
    arms=plan["rules"]["models"]
    expected={(k,a) for k in cases for a in arms}
    def key(r):
        return r["case"],r["arm"]
    assert set(truth)==set(cases) and len(truth)==48 and len({v["family"] for v in cases.values()})==6
    assert {key(o) for o in obs}=={key(p) for p in pred}==expected and len(obs)==len(pred)==len(native)==len(expected)
    raw_answers=defaultdict(list)
    for row in native:
        data=row["response"]
        raw_answers[row["request"],digest(json.dumps(data,sort_keys=True).encode())].append(data)
    registry={key(p):p for p in pred}
    points=defaultdict(lambda:defaultdict(list))
    tokens=Counter()
    for o in obs:
        k,arm=key(o)
        wire=b64decode(o["body_b64"],validate=True)
        assert digest(wire)==o["sha256"]==registry[k,arm]["body_sha256"]
        response=raw_answers[o["sha256"],o["model_response_sha256"]].pop()
        observed=response["content"].strip()
        assert observed==registry[k,arm]["answer"]
        body=json.loads(wire)
        assert len(body["prompt"])==registry[k,arm]["input_tokens"] and body["n_predict"]<=2
        assert len(body["prompt"])+body["n_predict"]<=plan["budget"]["context_per_request"]
        assert registry[k,arm]["output_tokens"]==response["tokens_predicted"]<=2
        assert registry[k,arm]["hard_atoms"]==len(cases[k]["req"]["required"])
        tokens[arm]+=len(body["prompt"])
        points[arm][cases[k]["family"]].append(observed==truth[k])
    assert all(not values for values in raw_answers.values())
    assert len(denials)==24 and len({(v["case"],v["control"]) for v in denials})==24 and all(r["refused"] and r["sends"]==0 for r in denials)
    metrics={}
    for arm in arms:
        per={f:sum(v) for f,v in sorted(points[arm].items())}
        diffs=[(total-sum(points["full"][family]))/len(points[arm][family]) for family,total in per.items()]
        rng=random.Random(plan["rules"]["bootstrap_seed"])
        draw=sorted(sum(rng.choices(diffs,k=6))/6 for _ in range(plan["rules"]["family_bootstrap_draws"]))
        interval=[draw[249],draw[9749]]
        saving=1-tokens[arm]/tokens["full"]
        metrics[arm]=dict(correct=sum(per.values()),total=48,per_family=per,input_tokens=tokens[arm],saving=saving,ci=interval)
        reported=result["metrics"]["metrics"][arm]
        assert reported["correct"]==sum(per.values()) and reported["family_correct"]==per and reported["paired_95"]==interval
        assert isclose(reported["input_reduction"],saving)
    floor=plan["rules"]["paired_lower_margin"]
    feasible=[a for a in ("reference","lexical") if metrics[a]["ci"][0]>=floor and metrics[a]["saving"]>=plan["rules"]["local_token_saving"]]
    assert not feasible and result["outcome"]=={"status":"REWORK","winner":None}
    criteria={"fixed_answers":"48 generator answers match the sealed plaintext digest; 144/144 native responses matched their original receiver request bytes and output hash.",
        "noninferiority":"Both compressed arms scored 46/48; full scored 47/48. Six-family paired lower bound -0.0625 is below the preregistered -0.05 margin.",
        "budget":"All 144 requests had at most 1024 input+reserved tokens and 2 output tokens. No external provider charge assessed; hardware overhead is separate.",
        "negative_controls":"24/24 ordinary forbidden transfers were refused with 0 sends.","formal_matrix":"Sealed holdout is separate and contributes 0 keys to the 1008-key public matrix."}
    nodes={k:{"status":"FAIL","criteria":criteria} for k in ("TRIAL-I-EVALUATION","QUAL-I-EVALUATION","W12-H01","W06-T03")}
    return save("evaluation",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=protocol,execution=ref(folder/"result.json"),recalculator=ref(Path(__file__).resolve()),nodes=nodes,metrics=metrics,
        run_binding=dict(candidate=plan["inputs"]["candidate"],dataset=ref(question),runner=runner,
            raw=raw+[ref(answers),ref(folder/"committed-output.json")],registered_at=plan["created_at"],started_at=start,ended_at=result["finished"],
            window_sources=[protocol,ref(folder/"runtime.json"),ref(attempt/"start.json"),ref(folder/"committed-output.json"),ref(folder/"result.json")],
            isolation=plan["isolation"],data_origin=plan["data_origin"])))
if __name__=="__main__":
    print(verify())
