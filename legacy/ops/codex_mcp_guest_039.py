"""Operate the named offline client and transparently forward its child server's stdio."""
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep


def relay():
    channel = Path("/channel") / str(os.getpid())
    req = channel.with_suffix(".req")
    res = channel.with_suffix(".res")
    with req.open("xb",buffering=0) as target:
        def to_server():
            for line in sys.stdin.buffer:
                target.write(line)
        Thread(target=to_server,daemon=True).start()
        while not res.exists():
            sleep(.02)
        with res.open("rb") as source:
            while True:
                line=source.readline()
                if line:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
                else:
                    sleep(.02)


def client():
    os.setgroups([])
    os.setgid(61342)
    os.setuid(61342)
    os.chdir("/work")
    conf=Path(os.environ["CODEX_HOME"])
    conf.mkdir()
    (conf/"config.toml").write_text('''model_provider = "no_model"
model = "unused-fixture"
[model_providers.no_model]
name = "No generation in this probe"
base_url = "http://127.0.0.1:9/v1"
wire_api = "responses"
[analytics]
enabled = false
[feedback]
enabled = false
[mcp_servers.eaief]
command = "/usr/bin/python3"
args = ["-I", "-B", "/probe.py", "relay"]
startup_timeout_sec = 25
[projects."/work"]
trust_level = "trusted"
''')
    version=subprocess.check_output(["/tool/codex","--version"],text=True).strip()
    transcript=[]
    excluded_notifications={}
    number=0
    with subprocess.Popen(["/tool/codex","app-server"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=sys.stderr,text=True,bufsize=1) as host:
        def send(record):
            host.stdin.write(json.dumps(record)+"\n")
            host.stdin.flush()
        def request(method,params):
            nonlocal number
            number+=1
            record=dict(id=number,method=method,params=params)
            send(record)
            for line in host.stdout:
                message=json.loads(line)
                if message.get("id")==number and "method" not in message:
                    if "error" in message:
                        raise RuntimeError(str(message["error"]))
                    transcript.append(dict(request=record,result=message["result"]))
                    return message["result"]
                if "method" in message:
                    name=message["method"]
                    excluded_notifications[name]=excluded_notifications.get(name,0)+1
            raise RuntimeError("App-server ended before its response")
        try:
            request("initialize",dict(clientInfo=dict(name="eaief-ci",version="1"),capabilities=dict(experimentalApi=True)))
            send(dict(method="initialized",params={}))
            t=request("thread/start",dict(cwd="/work",ephemeral=True,approvalPolicy="never",sandbox="read-only"))
            ident=t["thread"]["id"]
            end=monotonic()+35
            while True:
                state=request("mcpServerStatus/list",dict(threadId=ident,serverName="eaief",limit=4))
                if any({"capabilities","invoke"} <= set(s.get("tools",{})) for s in state["data"]):
                    break
                if monotonic()>=end:
                    raise RuntimeError("MCP server tools were unavailable: "+str(state))
                sleep(.2)
            cp=["checkpoint_revision"]
            operations=[("capabilities",{}),
                ("invoke",dict(operation="project_context",arguments=dict(generation=1,fields=cp))),
                ("invoke",dict(operation="resume_task",arguments=dict(generation=1,fields=["task_state","step_state"]))),
                ("invoke",dict(operation="read_operation",arguments=dict(generation=1,fields=["operation_state"])))]
            handoff=("invoke",dict(operation="handoff_task",arguments=dict(generation=1,fields=cp,recipient="agent-two",key="codex-mcp-039")))
            cap=("capabilities",{})
            recipient_resume=("invoke",dict(operation="resume_task",arguments=dict(generation=1,fields=cp)))
            phases={"send":[*operations,handoff,handoff,cap],"reconnect":[cap,handoff],
                    "receive":[cap,recipient_resume,operations[3]]}
            for tool,arguments in phases[sys.argv[2]]:
                request("mcpServer/tool/call",dict(threadId=ident,server="eaief",tool=tool,arguments=arguments))
        finally:
            host.terminate()
    print(json.dumps(dict(phase=sys.argv[2],client=version,uid=os.getuid(),routes=Path("/proc/net/route").read_text(),
        thread=ident,transcript=transcript,notifications=excluded_notifications)))


if __name__=="__main__":
    (relay if sys.argv[1]=="relay" else client)()
