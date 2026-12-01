"""Independently derive synthetic answers and inspect the actual Qwen token stream."""
from base64 import b64decode
from collections import Counter, defaultdict
from datetime import datetime
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import random
import re
import struct
import sys
from tempfile import gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, read, checked, ref, digest, save


def vocabulary(weight):
    """Read GGUF's declared GPT-2 vocabulary, without loading inference or scoring code."""
    with weight.open("rb") as fp:
        def number(fmt):
            return struct.unpack("<"+fmt,fp.read(struct.calcsize("<"+fmt)))[0]
        def val(tag):
            if tag==8:
                return fp.read(number("Q")).decode()
            if tag==9:
                kind, count=number("I"),number("Q")
                return [val(kind) for _ in range(count)]
            return number({0:"B",1:"b",2:"H",3:"h",4:"I",5:"i",6:"f",7:"?",10:"Q",11:"q",12:"d"}[tag])
        assert fp.read(4)==b"GGUF" and number("I")==3
        number("Q")
        for _ in range(number("Q")):
            key=val(8); value=val(number("I"))
            if key=="tokenizer.ggml.tokens":
                return value
    raise ValueError("No token vocabulary")


def verify():
    d=OUT.parent/"evaluation/q06-confirmation"
    plan,run,runtime,commit=[read(d/n) for n in ("protocol.json","result.json","runtime.json","committed-output.json")]
    prior=read(checked(plan["original_result"]))
    assert prior["outcome"]["status"]=="REWORK" and plan["candidate"]==ref(ROOT/"evidence/reference-revision/20261130/reference-product-013/EAIEF-REF.zip")
    assert runtime["original_driver"]["sha256"]==plan["runtime"]["sha256"]
    checked(runtime["driver"]);checked(runtime["original_driver"])
    attempt=d/commit["attempt"]
    rawrefs=[ref(attempt/n) for n in commit["files"]]
    assert all(r["sha256"]==commit["files"][Path(r["path"]).name] for r in rawrefs)
    assert run["raw"]==ref(d/"committed-output.json") and run["protocol"]==ref(d/"protocol.json")
    start=read(attempt/"start.json")["at"]
    times=list(map(datetime.fromisoformat,[plan["registered_at"],runtime["registered_at"],start,commit["at"],run["finished"]]))
    assert times==sorted(times)
    cases={r["case"]:r for r in read(d/"questions.json")};answers=read(d/"answers.json")
    assert not cases.keys() & {v["case"] for v in read(d.parent/"q06/questions.json")}
    assert ref(d/"answers.json")["sha256"]==plan["answer_sha256"] and ref(d/"questions.json")["sha256"]==plan["question_sha256"]
    source, atoms = {},{}
    for key,item in cases.items():
        req=item["req"]
        hard=[x for x in item["snap"]["items"] if x["kind"] in req["required"] and x["scope"]==req["scope"] and x["tenant"]==req["tenant"] and x["approved"]
              and x["valid_from"]<=req["as_of"]<x["valid_until"] and x["known"]<=req["as_of"]]
        assert {x["kind"] for x in hard}==set(req["required"]) and len(hard)==2
        value,=[v for v in hard if v["kind"]=="value"]
        number=int(re.search(r" is (\d+) "+re.escape(value["unit"])+r"\b",value["text"])[1])
        source[key]="ABC"[item["options"].index(number)]
        atoms[key]=[v for r in hard for v in (r["root"],r["text"],r["unit"])]
    assert source==answers and len(source)==48
    weights=Path(gettempdir())/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
    with weights.open("rb") as stream:
        assert file_digest(stream,"sha256").hexdigest()==read(d.parent/"q06/protocol.json")["weights"]
    vocab=vocabulary(weights)
    def observations(name):
        return [json.loads(v) for v in gzip.decompress((attempt/(name+".jsonl.gz")).read_bytes()).splitlines()]
    native=defaultdict(list)
    for r in observations("native-responses"):
        native[r["request"],digest(json.dumps(r["response"],sort_keys=True).encode())].append(r["response"])
    pred={(r["case"],r["arm"]):r for r in observations("predictions")}
    output={};tokens=Counter(); wire=observations("receiver")
    for r in wire:
        key,arm=r["case"],r["arm"]; body=b64decode(r["body_b64"],validate=True)
        assert digest(body)==r["sha256"]==pred[key,arm]["body_sha256"]
        packet=json.loads(body); ids=packet["prompt"]
        prompt="".join(vocab[i] for i in ids).replace("Ġ"," ").replace("Ċ","\n")
        # Source roots may use normal JSON quoting in full or compact rendering.
        assert all(v in prompt for v in atoms[key]) and plan["common_guidance"] in prompt
        assert len(ids)+packet["n_predict"]<=1024 and packet["n_predict"]==2
        actual=native[r["sha256"],r["model_response_sha256"]].pop()
        assert actual["content"].strip()==pred[key,arm]["answer"] and actual["tokens_predicted"]==pred[key,arm]["output_tokens"]<=2
        output[key,arm]=actual["content"].strip();tokens[arm]+=len(ids)
    assert len(wire)==len(output)==len(pred)==144 and not any(native.values())
    blocked=observations("denials")
    assert len({(r["case"],r["control"]) for r in blocked})==len(blocked)==24 and all(r["refused"] and r["sends"]==0 for r in blocked)
    families=sorted({c["family"] for c in cases.values()})
    performance={}
    for arm in ("full","reference","lexical"):
        cells={f:[k for k,c in cases.items() if c["family"]==f] for f in families}
        correctness={f:sum(output[k,arm]==source[k] for k in keys) for f,keys in cells.items()}
        delta=[(correctness[f]-sum(output[k,"full"]==source[k] for k in keys))/len(keys) for f,keys in cells.items()]
        rng=random.Random(plan["rules"]["bootstrap_seed"])
        draw=sorted(sum(rng.choices(delta,k=6))/6 for _ in range(plan["rules"]["family_bootstrap_draws"]))
        stats=dict(correct=sum(correctness.values()),family_correct=correctness,paired_95=[draw[249],draw[9749]],
                   input_reduction=1-tokens[arm]/tokens["full"],input_tokens=tokens[arm])
        assert all(run["metrics"]["metrics"][arm][k]==v for k,v in stats.items())
        performance[arm]=stats
    assert performance["reference"]["paired_95"][0]>=plan["rules"]["paired_lower_margin"] and performance["reference"]["input_reduction"]>=plan["rules"]["local_token_saving"]
    evidence=ref(d/"result.json")
    technical={"hard_controls":"Decoded the GGUF token stream for 144 requests: original two required atoms' source references, text and units present in every arm; 24/24 denials, 0 sends; each request and response within 1024/2 tokens.",
       "registered_primary":"Reference 31/48 versus full 28/48; paired lower bound +0.020833, upper +0.104167; 39.99% input saving. Lexical measured descriptively.",
       "scope":"All six families in this new panel used the same guidance. This is a scoped relative comparison, not evidence that 31/48 equals exact answers or that this candidate improved across unequal panels."}
    required="17/48 answers from the preferred arm differed from independently derived source gold. The 100% deterministic gold condition was not met."
    nodes={k:dict(status="FAIL",criteria={**technical,"deterministic_gold":required}) for k in ("TRIAL-I-EVALUATION","QUAL-I-EVALUATION")}
    nodes["W12-H01"]=dict(status="PARTIAL",criteria={**technical,"quality":"Only global margin and savings decided before the run. Weakest-layer absolute acceptance and complete decision-loss classes for the full benchmark not established."})
    nodes["W06-T03"]=dict(status="PARTIAL",criteria={**technical,"coverage":"The reference winner was prespecified; lexical was expressly descriptive. This program did not preregister an acceptance decision for every non-control strategy in the card."})
    return save("evaluation-confirmation",dict(revision=plan["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=ref(d/"protocol.json"),execution=evidence,recalculator=ref(Path(__file__).resolve()),nodes=nodes,performance=performance,prior=plan["original_result"],
        run_binding=dict(candidate=plan["candidate"],dataset=ref(d/"questions.json"),runner=runtime["driver"],raw=rawrefs+[ref(d/"answers.json"),ref(d/"committed-output.json")],
                         registered_at=plan["registered_at"],started_at=start,ended_at=run["finished"],isolation=plan["environment"],data_origin="SYNTHETIC",
                         window_sources=[ref(d/n) for n in ("protocol.json","runtime.json","committed-output.json","result.json")]+[ref(attempt/"start.json")])))

if __name__=="__main__":
    print(verify())
