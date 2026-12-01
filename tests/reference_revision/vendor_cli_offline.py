"""Operate the two real CLI clients and local GGUF inside an already confined reference namespace."""
import ctypes
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.request import Request,urlopen

PROOF=Path("/proof")
FIXTURE=json.loads(Path("/fixture.json").read_bytes())
MODEL="eaief-qwen"
API="http://127.0.0.1:19101"
BASE="http://127.0.0.1:19080"


def write(name,data):
    (PROOF/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")


def low():
    os.setgroups([]);os.setgid(61342);os.setuid(61342)
    assert ctypes.CDLL(None).prctl(38,1,0,0,0)==0


def json_call(path,body):
    with urlopen(Request(API+path,data=json.dumps(body).encode(),headers={"Content-Type":"application/json"}),timeout=45) as r:
        return json.load(r)


class Adapter(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def respond(self,status,payload,kind="application/json"):
        raw=payload.encode() if isinstance(payload,str) else json.dumps(payload).encode()
        self.send_response(status);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)

    def do_GET(self):
        self.respond(200,{"object":"list","data":[{"id":MODEL,"object":"model","owned_by":"local"}]})

    def do_POST(self):
        length=int(self.headers.get("Content-Length",0))
        if not 0<length<1024*1024:return self.respond(413,{"error":"invalid bounded fixture body"})
        raw=self.rfile.read(length); request=json.loads(raw)
        if self.path.endswith("/count_tokens"):
            return self.respond(200,{"input_tokens":len(json_call("/tokenize",{"content":json.dumps(request.get("messages",[]))})["tokens"])})
        path=self.path.split("?")[0].rstrip("/")
        host="codex" if path=="/v1/responses" else "claude" if path=="/v1/messages" else None
        if not host:return self.respond(404,{"error":"unregistered local operation"})
        desired=FIXTURE["fixtures"][host]
        messages=request.get("input") if host=="codex" else request.get("messages")
        messages=messages if isinstance(messages,list) else []
        user_text=[]
        for msg in messages:
            if not isinstance(msg,dict) or msg.get("role")!="user":continue
            blocks=msg.get("content",[])
            if isinstance(blocks,str):user_text.append(blocks)
            elif isinstance(blocks,list):user_text.extend(b.get("text","") for b in blocks if isinstance(b,dict))
        if desired not in user_text or host in self.server.outputs:
            self.server.rejections.append({"host":host,"path":path,"body_sha":sha256(raw).hexdigest(),"user_blocks":len(user_text),
                                           "matched":desired in user_text})
            return self.respond(409,{"error":"unapproved or repeated request"})
        # The real extracted final user block is the only permitted prompt for this protocol mapping.
        prompt=next(t for t in user_text if t==desired)
        self.server.outputs[host]={"pending":True,"request_sha256":sha256(raw).hexdigest(),"began_ns":time.time_ns()}
        if "--native-chat" in sys.argv:
            cap=FIXTURE["limits"]["maximum_output_tokens_each"]
            generation=json_call("/v1/chat/completions",{"model":MODEL,"messages":[{"role":"user","content":prompt}],
                                  "max_tokens":cap,"temperature":0,"stream":False,"seed":17})
            text=generation["choices"][0]["message"]["content"]
            usage={"input_tokens":generation["usage"]["prompt_tokens"],"output_tokens":generation["usage"]["completion_tokens"]}
        else:
            cap=FIXTURE["limits"]["predicted_tokens_per_generation"]
            generation=json_call("/completion",{"prompt":prompt,"n_predict":cap,"cache_prompt":False,"temperature":0,"seed":17})
            text=generation["content"]; usage={"input_tokens":generation["tokens_evaluated"],"output_tokens":generation["tokens_predicted"]}
        assert 0<usage["output_tokens"]<=cap and usage["input_tokens"]>0 and isinstance(text,str)
        self.server.outputs[host].update(pending=False,ended_ns=time.time_ns(),path=path,prompt=prompt,native=generation,
            response_text=text,usage=usage,client_stream=bool(request.get("stream")),host=host)
        write("native-generations.json",self.server.outputs)
        if host=="claude":
            body={"id":"msg_local","type":"message","role":"assistant","model":request["model"],"content":[{"type":"text","text":text}],
                  "stop_reason":"end_turn","stop_sequence":None,"usage":usage}
            if not request.get("stream"):return self.respond(200,body)
            events=[("message_start",{"type":"message_start","message":dict(body,content=[],stop_reason=None,usage={**usage,"output_tokens":0})}),
                    ("content_block_start",{"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}),
                    ("content_block_delta",{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":text}}),
                    ("content_block_stop",{"type":"content_block_stop","index":0}),
                    ("message_delta",{"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":None},"usage":{"output_tokens":usage["output_tokens"]}}),
                    ("message_stop",{"type":"message_stop"})]
        else:
            item={"id":"msg_local","type":"message","role":"assistant","status":"completed","content":[{"type":"output_text","text":text,"annotations":[]}]}
            body={"id":"resp_local","object":"response","created_at":int(time.time()),"status":"completed","model":request["model"],"output":[item],
                  "usage":dict(usage,total_tokens=sum(usage.values()))}
            if not request.get("stream"):return self.respond(200,body)
            events=[("response.created",{"response":dict(body,status="in_progress",output=[])}),
                    ("response.output_item.added",{"output_index":0,"item":dict(item,status="in_progress",content=[])}),
                    ("response.output_text.delta",{"item_id":"msg_local","output_index":0,"content_index":0,"delta":text}),
                    ("response.output_text.done",{"item_id":"msg_local","output_index":0,"content_index":0,"text":text}),
                    ("response.output_item.done",{"output_index":0,"item":item}),("response.completed",{"response":body})]
            events=[(tag,dict(payload,type=tag,sequence_number=i)) for i,(tag,payload) in enumerate(events)]
        return self.respond(200,"".join(f"event: {tag}\ndata: {json.dumps(data)}\n\n" for tag,data in events),"text/event-stream")


def run():
    home=Path("/home/guest");devs=Path("/proc/net/dev").read_text();routes=Path("/proc/net/route").read_text()
    assert {line.split(":")[0].strip() for line in devs.splitlines() if ":" in line}=={"lo"} and len(routes.splitlines())==1
    assert not any(home.iterdir()) and not Path("/mnt/host").exists()
    env=dict(HOME=str(home),PATH="/usr/bin:/bin:/tool",LANG="C.UTF-8",NO_PROXY="127.0.0.1,localhost",
             ANTHROPIC_BASE_URL=BASE,ANTHROPIC_API_KEY="synthetic-local-only",CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
             DISABLE_TELEMETRY="1",DISABLE_AUTOUPDATER="1",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="2")
    adapter=HTTPServer(("127.0.0.1",19080),Adapter);adapter.outputs={};adapter.rejections=[]
    worker=threading.Thread(target=adapter.serve_forever,daemon=True);worker.start()
    result={}
    with (PROOF/"model.log").open("wb") as log:
        proc=subprocess.Popen(["/usr/bin/llama-server","-m","/data/model.gguf","--host","127.0.0.1","--port","19101",
            "-t","2","-c","2048","--parallel","1","--no-warmup","--alias",MODEL],cwd="/work",env=env,preexec_fn=low,stdout=log,stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                try:
                    with urlopen(API+"/health",timeout=.5) as r:
                        if r.status==200:break
                except OSError:
                    if proc.poll() is not None:raise RuntimeError("local model exited during load")
                    time.sleep(.25)
            else:raise RuntimeError("local model unavailable")
            commands={"codex":["/tool/codex","-c",'model_provider="reference"','-c','model_providers.reference.name="EAIEF"',
                "-c",'model_providers.reference.base_url="'+BASE+'/v1"',"-c",'model_providers.reference.wire_api="responses"',
                "-c","model_providers.reference.requires_openai_auth=false","-c","model_providers.reference.supports_websockets=false",
                "-c","analytics.enabled=false","-c","check_for_update_on_startup=false","exec","--ephemeral","--skip-git-repo-check",
                "--sandbox","read-only","--json","-m",MODEL,FIXTURE["fixtures"]["codex"]],
                "claude":["/tool/claude","--bare","--no-session-persistence","--disable-slash-commands","--tools","",
                "--strict-mcp-config","--mcp-config",'{"mcpServers":{}}',"--model",MODEL,"--output-format","json","-p",FIXTURE["fixtures"]["claude"]]}
            for host,cmd in commands.items():
                selected={arg for arg in sys.argv[1:] if arg in commands}
                if selected and host not in selected:continue
                t=time.time_ns()
                try:
                    outcome=subprocess.run(cmd,cwd="/work",preexec_fn=low,env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=55)
                    result[host]={"exit":outcome.returncode,"stdout":outcome.stdout.decode(errors="replace"),"stderr":outcome.stderr.decode(errors="replace")}
                except subprocess.TimeoutExpired:
                    result[host]={"exit":"timeout"}
                result[host].update(start=t,end=time.time_ns())
                write("client-results.json",result)
        finally:
            if proc.poll() is None:proc.terminate();proc.wait(timeout=12)
            adapter.shutdown()
            write("network.json",dict(before=devs,after=Path("/proc/net/dev").read_text(),routes=routes,rejections=adapter.rejections,
                                      cli_uid=61342,client_pid_namespace=os.readlink("/proc/self/ns/pid"),model_pid=proc.pid))


if __name__=="__main__":run()
