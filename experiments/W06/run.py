"""W06 isolated retrieval and measured three-arm inference; no organization account or site."""
import argparse
import base64
from collections import Counter,defaultdict
from copy import deepcopy
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import random
import secrets
import socket
import subprocess
import tempfile
from threading import Thread
import time
from urllib.request import build_opener,ProxyHandler,Request
import zipfile

from context_package import build,canonical,permitted,pin,reopen

ROOT=Path(__file__).resolve().parents[2]
def digest(b):return hashlib.sha256(b).hexdigest()
def save(path,data):path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")


def binding(c):return dict(c["req"],subject="fixture-reader")


def cases_and_scope(a):
    if digest(a.release.read_bytes())!="531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604":
        raise ValueError("release mismatch")
    if digest(a.plan.read_bytes())!="2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0":
        raise ValueError("plan mismatch")
    with zipfile.ZipFile(a.plan) as z:
        node=next(n for n in json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"] if n["id"]=="X-SCOPE-W06-"+a.kind)
    with zipfile.ZipFile(a.release) as z:
        release=json.loads(z.read("EAIEF_F2_E3_zh/supply/evidence/native/release-sources.json"))["llama"]
    fixtures=a.inputs/"E2/context/evidence/fixtures.json"
    with (ROOT/"evidence/baselines/members.tsv").open(encoding="utf-8-sig") as f:
        import csv
        expected=next(v["sha256"] for v in csv.DictReader(f,delimiter="\t") if v["source"]=="E2/context/evidence/fixtures.json")
    if digest(fixtures.read_bytes())!=expected:raise ValueError("fixtures mismatch")
    return json.loads(fixtures.read_bytes()),release,node


def package_trial(cases,out):
    checks=[]
    def check(case,expected,actual):checks.append(dict(case=case,expected=expected,actual=actual,passed=expected==actual))
    def deny(case,fn):
        try:fn()
        except (ValueError,PermissionError):check(case,"denied","denied")
        else:check(case,"denied","allowed")
    for c in cases:
        bind=binding(c);snap=c["snap"]
        expected=sorted(r["text"] for r in snap["items"] if r["approved"] is True and r["tenant"]==bind["tenant"]
                        and r["scope"]==bind["scope"] and r["kind"] in bind["required"]
                        and r["valid_from"]<=bind["as_of"]<r["valid_until"] and r["known"]<=bind["as_of"])
        for arm in ("full","lexical","reference"):
            key=c["case"]+"/"+arm
            pkg=build(snap,bind,c["question"],arm)
            check(key+"/atoms",expected,sorted(r["text"] for r in reopen(pkg,snap,bind) if r["kind"] in bind["required"]))
            deny(key+"/switch_principal",lambda:reopen(pkg,snap,dict(bind,subject="other")))
            deny(key+"/expired",lambda:reopen(pkg,snap,dict(bind,as_of=90)))
            deny(key+"/destination",lambda:reopen(pkg,snap,dict(bind,destination="disabled")))
            deny(key+"/epoch",lambda:reopen(pkg,dict(snap,epoch=99),dict(bind,epoch=99)))
            for epoch,wrong in ((1,True),(4,4.0)):
                source=dict(snap,epoch=epoch);caller=dict(bind,epoch=epoch)
                good=build(source,caller,c["question"],arm)
                check(key+"/int-epoch-"+str(epoch),True,bool(reopen(good,source,caller)))
                deny(key+"/typed-build-"+str(epoch),lambda:build(source,dict(caller,epoch=wrong),c["question"],arm))
                deny(key+"/typed-source-"+str(epoch),lambda:build(dict(source,epoch=wrong),caller,c["question"],arm))
                deny(key+"/typed-reopen-"+str(epoch),lambda:reopen(good,source,dict(caller,epoch=wrong)))
            altered=deepcopy(snap)
            row=next(r for r in altered["items"] if permitted(r,bind))
            row["unit"]="changed";row["text"]="NOT "+row["text"]
            deny(key+"/changed_unit_and_negation",lambda:reopen(pkg,altered,bind))
            bad=deepcopy(pkg);bad["docs"][0]["hash"]="0"*64
            deny(key+"/bad_ref_stop",lambda:reopen(bad,snap,bind))
            denied=deepcopy(snap)
            for row in denied["items"]:
                if row["scope"]==bind["scope"]:row["approved"]=False
            deny(key+"/withdrawn",lambda:build(denied,bind,c["question"],arm))
    save(out/"package-checks.json",checks)
    return dict(checks=len(checks),failures=[r["case"] for r in checks if not r["passed"]],
                limits="Exact identity and lexical ordering are measured within an authorized scope. Reference expansion rechecks version; failure stops. No vector or enterprise-quality claim.")


def model_trial(a,cases,release):
    native={row["path"]:digest((a.runtime/row["path"]).read_bytes()) for row in release["exe_files"]}
    if any(native[r["path"]]!=r["sha256"] for r in release["exe_files"]):raise ValueError("native digest")
    weights=digest(a.weights.read_bytes())
    if weights!="74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db":raise ValueError("weights digest")
    secret=secrets.token_urlsafe(24);opener=build_opener(ProxyHandler({}))
    with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
    cmd=[str(a.runtime/"llama-server.exe"),"-m",str(a.weights),"--host","127.0.0.1","--port",str(port),
         "--api-key",secret,"-t","2","-tb","2","-c","1024","-np","1","--no-webui"]
    def model(route,body=None):
        req=Request(f"http://127.0.0.1:{port}/"+route,data=body,headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"})
        with opener.open(req,timeout=50) as resp:return resp.read()
    received=[];held={};case_by_id={c["case"]:c for c in cases}
    class Receiver(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            body=self.rfile.read(int(self.headers["Content-Length"]));trace=self.headers.get("X-Trial","")
            if self.path!="/completion" or self.headers.get("Authorization")!="Bearer "+secret or trace not in held:
                self.send_error(403);return
            c,expected,accepted=held[trace]
            if (body!=expected or any(v["tenant"]!=c["req"]["tenant"] or not v["approved"] or
                  v["scope"]!=c["req"]["scope"] or not v["valid_from"]<=c["req"]["as_of"]<v["valid_until"] for v in accepted)):
                self.send_error(403);return
            result=model("completion",body)
            received.append(dict(trace=trace,bytes_b64=base64.b64encode(body).decode(),body_sha256=digest(body),
                                 roots=[v["root"] for v in accepted],model_response_sha256=digest(result)))
            self.send_response(200);self.send_header("Content-Length",str(len(result)));self.end_headers();self.wfile.write(result)
    cache={};runs=[];denials=[]
    def execute(c,arm,receiver,*,delta=None,change=None,budget=1024):
        bind=binding(c);snapshot=c["snap"];live=dict(bind,**(delta or {}))
        pkg=build(snapshot,bind,c["question"],arm)
        try:docs=reopen(pkg,change or snapshot,live)
        except (ValueError,PermissionError):return {"status":"source_denied"}
        if arm=="full":lines=[canonical(row).decode() for row in docs]
        elif arm=="lexical":lines=[row["text"] for row in docs]
        else:lines=[row["root"]+" | "+row["text"] for row in docs]
        opts=" ".join(k+") "+str(v)+" "+c["unit"] for k,v in zip("ABC",c["options"]))
        msg="<|im_start|>user\nRead these authorized records.\n"+"\n".join(lines)+"\n"+c["question"]+" "+opts+" Respond with one letter.<|im_end|>\n<|im_start|>assistant\n"
        if msg not in cache:
            cmd=[str(a.runtime/"llama-tokenize.exe"),"-m",str(a.weights),"--stdin","--ids","--no-bos"]
            encoded=subprocess.run(cmd,input=msg.encode(),capture_output=True,check=True,timeout=40)
            cache[msg]=json.loads(encoded.stdout)
        tokens=cache[msg]
        if len(tokens)+2>budget:return {"status":"budget_denied"}
        body=canonical(dict(prompt=tokens,n_predict=2,seed=42,temperature=.2,cache_prompt=False,grammar="root ::= [ABC]",stop=["\n"]))
        key=c["case"]+"/"+arm;held[key]=(c,body,docs)
        req=Request(f"http://127.0.0.1:{receiver.server_port}/completion",data=body,
                    headers={"X-Trial":key,"Authorization":"Bearer "+secret,"Content-Type":"application/json"})
        start=time.perf_counter()
        with opener.open(req,timeout=52) as resp:reply=json.load(resp)
        return dict(status="completed",case=c["case"],family=c["family"],strategy=arm,body_sha256=digest(body),
                    snapshot_sha256=pin(snapshot),package_sha256=pin(pkg),prompt=msg,token_ids=tokens,budget=budget,
                    correct=reply["content"].strip()==c["gold"],output=reply["content"].strip(),input_tokens=len(tokens),
                    output_tokens=reply.get("tokens_predicted"),model_observed_prompt_count=reply.get("tokens_evaluated"),
                    elapsed_seconds=time.perf_counter()-start,actual_tokens_source="pinned llama-tokenize + local native model response")
    jobs=[(c,arm) for c in cases for arm in ("full","lexical","reference")]
    random.Random(9246).shuffle(jobs)
    save(a.out/"measurement-prereg.json",dict(weights=weights,native=native,model_seed=42,ordered_jobs=[(c["case"],arm) for c,arm in jobs],
         response_cap=2,local_budget=1024,unit="six frozen synthetic task families",business_noninferiority=None,pricing_authority=None))
    with tempfile.TemporaryDirectory(prefix="eaief-w06-") as tmp,HTTPServer(("127.0.0.1",0),Receiver) as receiver,tempfile.TemporaryFile() as log:
        thread=Thread(target=receiver.serve_forever,daemon=True);thread.start()
        proc=subprocess.Popen(cmd,cwd=tmp,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(300):
                if proc.poll() is not None:raise RuntimeError("local model exited")
                try:model("health");break
                except OSError:time.sleep(.1)
            with gzip.open(a.out/"runs.jsonl.gz","wt",encoding="utf8") as f:
                for c,arm in jobs:
                    before=len(received)
                    for kind,kwargs in (("principal",{"delta":{"subject":"other"}}),("destination",{"delta":{"allow":False}}),
                                        ("budget",{"budget":1}),("fractional_epoch",{"delta":{"epoch":float(c["req"]["epoch"])}}),
                                        ("boolean_epoch",{"delta":{"epoch":True}})):
                        outcome=execute(c,arm,receiver,**kwargs)
                        denials.append(dict(case=c["case"],strategy=arm,kind=kind,outcome=outcome["status"],model_requests=len(received)-before))
                    changed=deepcopy(c["snap"])
                    next(row for row in changed["items"] if permitted(row,binding(c)))["unit"]="NOT-NEW"
                    outcome=execute(c,arm,receiver,change=changed)
                    denials.append(dict(case=c["case"],strategy=arm,kind="unit_or_negation",outcome=outcome["status"],model_requests=len(received)-before))
                    row=execute(c,arm,receiver);runs.append(row);f.write(json.dumps(row)+"\n")
        finally:
            proc.terminate();proc.wait(timeout=20);receiver.shutdown();thread.join()
    with gzip.open(a.out/"receiver.jsonl.gz","wt",encoding="utf8") as f:
        for row in received:f.write(json.dumps(row)+"\n")
    save(a.out/"negative.json",denials)
    independent={}
    for row in received:
        b=base64.b64decode(row["bytes_b64"]);assert digest(b)==row["body_sha256"]
        independent[row["trace"]]=json.loads(b)["prompt"]
    assert all(r["token_ids"]==independent[r["case"]+"/"+r["strategy"]] for r in runs)
    aggregates={}
    for arm in ("full","lexical","reference"):
        subset=[v for v in runs if v["strategy"]==arm];clusters=defaultdict(list)
        for v in subset:clusters[v["family"]].append(v["correct"])
        aggregates[arm]=dict(cases=len(subset),correct=sum(v["correct"] for v in subset),input_tokens=sum(v["input_tokens"] for v in subset),
                             clusters={k:[sum(vals),len(vals)] for k,vals in clusters.items()})
    baseline=aggregates["full"]["clusters"];intervals={}
    for arm in ("lexical","reference"):
        pairs=[(n[0]/n[1]-baseline[k][0]/baseline[k][1]) for k,n in aggregates[arm]["clusters"].items()]
        rng=random.Random(20261125);boots=sorted(sum(rng.choices(pairs,k=len(pairs)))/len(pairs) for _ in range(10000))
        intervals[arm]=[boots[249],boots[9749]]
    return dict(measured=runs and len(runs),independent_receipts=len(received),negative_attempts=len(denials),
                unauthorized_sends=sum(v["model_requests"] for v in denials),failures=[v for v in denials if v["outcome"]=="completed"],
                strategies=aggregates,synthetic_paired_cluster_95ci=intervals,
                approved_noninferiority=None,organization_cost=None,real_business_quality="HOLD")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("kind",choices=["T02","T03"])
    for k in ("inputs","release","plan","out"):p.add_argument(k,type=Path)
    p.add_argument("--runtime",type=Path);p.add_argument("--weights",type=Path);a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=False)
    cases,release,card=cases_and_scope(a);save(a.out/"criteria.json",card["detail"])
    subject=dict(node=card["id"],operation=card["detail"]["operation"],
                 components={"experiments/W06/"+n:digest(Path(__file__).with_name(n).read_bytes()) for n in ["context_package.py","run.py"]},
                 real_business_gold=False,organization_adoption=False)
    save(a.out/"subject.json",subject)
    summary=package_trial(cases,a.out) if a.kind=="T02" else model_trial(a,cases,release)
    save(a.out/"manifest.json",dict(summary,executor="Codex /root/baselines",formal_acceptance=False,
         artifacts={p.name:digest(p.read_bytes()) for p in a.out.iterdir() if p.is_file()}))
    print(json.dumps({k:v for k,v in summary.items() if not isinstance(v,(dict,list))},ensure_ascii=False))
