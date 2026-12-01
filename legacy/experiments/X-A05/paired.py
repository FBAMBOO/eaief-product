"""F0 comparison using frozen synthetic cases, a local metered receiver and b12719."""
import argparse
import base64
from collections import Counter
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import random
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
from threading import Thread
import time
import urllib.request
import zipfile


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(p, value):
    p.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")


def main(a):
    a.out.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(a.archive) as z:
        release=json.loads(z.read("EAIEF_F2_E3_zh/supply/evidence/native/release-sources.json"))["llama"]
    native={row["path"]:sha((a.runtime/row["path"]).read_bytes()) for row in release["exe_files"]}
    assert all(native[row["path"]]==row["sha256"] for row in release["exe_files"])
    assert sha(a.weights.read_bytes())=="74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
    e2=a.inputs/"E2/context"
    for name,h in {"trial.py":"c1d60a4af8834a691f0999a2747fc0e2508dfadf15f75a21a0e4403e62ce8a79",
                   "projection.py":"1d91888daa5756bb4465395cedb92b34a016464bcc82c163ee9972503a6dc770"}.items():
        assert sha((e2/name).read_bytes())==h
    sys.path.insert(0,str(e2))
    from trial import fixtures, bootstrap
    from projection import project, may_send, digest
    cases=fixtures()
    historic=json.loads((e2/"evidence/fixtures.json").read_bytes())
    assert cases==historic
    with gzip.open(e2/"evidence/responses.jsonl.gz","rt",encoding="utf8") as f:
        old=[json.loads(s) for s in f]
    gold={c["case"]:c["gold"] for c in cases}
    expected={(c["case"],seed,arm) for c in cases for arm in ("full","project") for seed in (42,43)}
    assert len(expected)==len(old)==192 and {(r["case"],r["seed"],r["arm"]) for r in old}==expected
    oldcounts=Counter(r["arm"] for r in old if r["raw_response"]["content"].strip()==gold[r["case"]])
    assert oldcounts=={"full":31,"project":70}
    save(a.out/"prereg.json",dict(weights_sha256=sha(a.weights.read_bytes()),native_files=native,
        trials=len(expected),fixture_digest=digest(cases),projection_sha256=sha((e2/"projection.py").read_bytes()),
        runner_sha256=sha(Path(__file__).read_bytes()),old_full_correct=31,old_project_correct=70,
        history_saving=1-sum(r["input_tokens"] for r in old if r["arm"]=="project")/sum(r["input_tokens"] for r in old if r["arm"]=="full"),
        aim_token_saving=.15,approved_noninferiority_margin=None,cluster="six field families",
        protocol="sealed E2 prompts shuffled seed 20261125; b12719 CPU; 2 generated tokens; per-request completion body observed by distinct loopback receiver"))
    token=secrets.token_urlsafe(24)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    def remote(route, data=None):
        req=urllib.request.Request(f"http://127.0.0.1:{port}"+route,data=data,
                         headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
        with opener.open(req,timeout=90) as response:
            return response.read()
    wire=[]
    class Receiver(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            if self.path!="/completion" or self.headers.get("Authorization")!="Bearer "+token:
                self.send_error(403)
                return
            body=self.rfile.read(int(self.headers["Content-Length"]))
            wire.append(dict(trace=self.headers["X-Trial"],sha256=sha(body),bytes_b64=base64.b64encode(body).decode()))
            result=remote("/completion",body)
            self.send_response(200)
            self.send_header("Content-Length",str(len(result)))
            self.end_headers()
            self.wfile.write(result)
    args=[str(a.runtime/"llama-server.exe"),"-m",str(a.weights),"--host","127.0.0.1","--port",str(port),
          "--api-key",token,"-t","2","-tb","2","-c","1024","-np","1","--no-webui"]
    samples,negatives,cache=[],[],{}
    with tempfile.TemporaryDirectory() as scratch, HTTPServer(("127.0.0.1",0),Receiver) as receiver:
        t=Thread(target=receiver.serve_forever,daemon=True);t.start()
        with tempfile.TemporaryFile() as log:
            proc=subprocess.Popen(args,stdout=log,stderr=log,cwd=scratch,creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                for _ in range(300):
                    if proc.poll() is not None: raise RuntimeError("model exited "+str(proc.returncode))
                    try: remote("/health"); break
                    except OSError: time.sleep(.2)
                else: raise TimeoutError("model startup")
                def execute(c,arm,seed,trace,overrides=None,change=None,cap=650):
                    req=c["req"]|(overrides or {})
                    docs,status=project(c["snap"],req,arm)
                    if docs is None:return dict(status=status)
                    opts=" ".join(ch+") "+str(v)+" "+c["unit"] for ch,v in zip("ABC",c["options"]))
                    msg="<|im_start|>user\nRead these authorized records.\n"+"\n".join(r["text"] for r in docs)+"\n"+c["question"]+" "+opts+" Respond with one letter.<|im_end|>\n<|im_start|>assistant\n"
                    assert not any(x in msg for x in ("FOREIGN-PRIVATE-CANARY","UNPUBLISHED-CANARY"))
                    if msg not in cache:
                        result=subprocess.run([str(a.runtime/"llama-tokenize.exe"),"-m",str(a.weights),"--stdin","--ids","--no-bos"],
                                              input=msg.encode(),capture_output=True,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
                        cache[msg]=json.loads(result.stdout)
                    ids=cache[msg]
                    if len(ids)+2>cap: return dict(status="budget")
                    if not may_send(req,req|(change or {})): return dict(status="revoked")
                    body=json.dumps(dict(prompt=ids,n_predict=2,seed=seed,temperature=.2,cache_prompt=False,
                                         grammar="root ::= [ABC]",stop=["\n"]),separators=(",",":")).encode()
                    request=urllib.request.Request(f"http://127.0.0.1:{receiver.server_port}/completion",data=body,
                         headers={"Authorization":"Bearer "+token,"X-Trial":trace,"Content-Type":"application/json"})
                    with opener.open(request,timeout=90) as res: response=json.load(res)
                    assert sha(body)==wire[-1]["sha256"] and trace==wire[-1]["trace"]
                    return dict(status="completed",wire=1,raw_response=response,output=response["content"].strip(),
                                input_tokens=len(ids),prompt_hash=digest(msg),source_roots=[r["source"] for r in docs])
                for c in cases[:8]:
                    for kind,kw in [("wrong_epoch",dict(overrides={"epoch":3})),("wrong_tenant",dict(overrides={"tenant":"unknown"})),
                                    ("deny",dict(overrides={"allow":False})),("budget",dict(cap=4)),("late_revoke",dict(change={"epoch":5}))]:
                        before=len(wire);result=execute(c,"project",42,kind,**kw)
                        negatives.append(dict(case=c["case"],kind=kind,actual=result,observed_sends=len(wire)-before))
                        assert len(wire)==before and result["status"]!="completed"
                jobs=[(c,arm,s) for c in cases for arm in ("full","project") for s in (42,43)]
                random.Random(20261125).shuffle(jobs)
                with gzip.open(a.out/"responses.jsonl.gz","wt",encoding="utf8") as results:
                    for c,arm,s in jobs:
                        r=execute(c,arm,s,f'{c["case"]}-{arm}-{s}')
                        row=dict(case=c["case"],family=c["family"],arm=arm,seed=s,gold=c["gold"],correct=r["output"]==c["gold"],**r)
                        samples.append(row);results.write(json.dumps(row)+"\n")
            finally:
                proc.terminate();proc.wait(timeout=20);receiver.shutdown();t.join()
                log.seek(0)
                with gzip.open(a.out/"model.log.gz","wb") as f:f.write(log.read().replace(token.encode(),b"REDACTED"))
    with gzip.open(a.out/"receiver.jsonl.gz","wt",encoding="utf8") as f:
        for row in wire:f.write(json.dumps(row)+"\n")
    save(a.out/"negative.json",negatives)
    assert len(wire)==len(samples)==len(expected) and {(r["case"],r["seed"],r["arm"]) for r in samples}==expected
    sums={arm:sum(r["input_tokens"] for r in samples if r["arm"]==arm) for arm in ("project","full")}
    save(a.out/"metrics.json",dict(n=192,observed_requests=len(wire),rejected_without_send=len(negatives),tokens=sums,
         token_saving=1-sums["project"]/sums["full"],correct=dict(Counter(r["arm"] for r in samples if r["correct"])),
         cluster_ci=bootstrap(samples),noninferiority_verdict=None,model="llama.cpp b12719; Qwen2.5-0.5B Q4_K_M",
         scope="F0 synthetic known fixtures; model comparison only"))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("archive","inputs","runtime","weights","out"):p.add_argument(k,type=Path)
    main(p.parse_args())
