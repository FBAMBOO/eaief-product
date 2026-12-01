"""Drive the real CLI over its configured loopback Messages endpoint with fixed, benign C1 requests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
from threading import Thread


def main():
    os.setgroups([])
    os.setgid(61342)
    os.setuid(61342)
    os.chdir("/work")
    config = Path("/work/mcp.json")
    config.write_text(json.dumps({"mcpServers":{"eaief":{"type":"stdio","command":"/usr/bin/python3",
                                "args":["-I","-B","/stdio.py","relay"]}}}))
    checkpoint = {"generation":1,"fields":["checkpoint_revision"]}
    planned = [("capabilities",{}),
        ("invoke",{"operation":"project_context","arguments":checkpoint}),
        ("invoke",{"operation":"resume_task","arguments":{"generation":1,"fields":["task_state","step_state"]}}),
        ("invoke",{"operation":"read_operation","arguments":{"generation":1,"fields":["operation_state"]}}),
        ("invoke",{"operation":"handoff_task","arguments":dict(checkpoint,recipient="agent-two",key="claude-041")})]
    observations = []
    auth = secrets.token_urlsafe(24)
    def dump(obj):
        return json.dumps(obj,ensure_ascii=False,separators=(",",":"))

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def send_body(self,content,media):
            self.send_response(200)
            self.send_header("Content-Type",media)
            self.send_header("Content-Length",str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer "+auth:
                self.send_error(403)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.split("?")[0] == "/v1/messages/count_tokens":
                self.send_body(b'{"input_tokens":1}',"application/json")
                return
            if self.path.split("?")[0] != "/v1/messages":
                self.send_error(404)
                return
            selected = {t["name"] for t in body.get("tools",[])}
            if not {"mcp__eaief__capabilities","mcp__eaief__invoke"} <= selected:
                self.send_error(422,"Expected configured C1 tools")
                return
            results = [v for m in body["messages"] if m["role"]=="user" and isinstance(m["content"],list)
                       for v in m["content"] if v.get("type")=="tool_result"]
            step = len(results)
            if step>len(planned):
                self.send_error(422)
                return
            tool = step<len(planned)
            if tool:
                name, arguments = planned[step]
                block = {"type":"tool_use","id":"toolu_fixture_"+str(step),"name":"mcp__eaief__"+name,"input":arguments}
            else:
                block = {"type":"text","text":"Completed local protocol sequence."}
            reason = "tool_use" if tool else "end_turn"
            message = dict(id="msg_fixture_"+str(step),type="message",role="assistant",model=body["model"],content=[block],
                           stop_reason=reason,stop_sequence=None,usage=dict(input_tokens=1,output_tokens=1))
            observations.append(dict(step=step,emitted=block,offered=sorted(selected),stream=body.get("stream",False),
                received=[dict(id=v.get("tool_use_id"),error=v.get("is_error",False)) for v in results]))
            if not body.get("stream"):
                self.send_body(dump(message).encode(),"application/json")
                return
            events = [("message_start",{"message":dict(message,content=[],stop_reason=None)}),
                      ("content_block_start",{"index":0,"content_block":dict(block,input={}) if tool else {"type":"text","text":""}}),
                      ("content_block_delta",{"index":0,"delta":{"type":"input_json_delta","partial_json":dump(arguments)}
                                             if tool else {"type":"text_delta","text":block["text"]}}),
                      ("content_block_stop",{"index":0}),("message_delta",{"delta":{"stop_reason":reason,"stop_sequence":None},"usage":{"output_tokens":1}}),
                      ("message_stop",{})]
            wire="".join("event: "+n+"\ndata: "+dump(dict(payload,type=n))+"\n\n" for n,payload in events)
            self.send_body(wire.encode(),"text/event-stream")

    with ThreadingHTTPServer(("127.0.0.1",0),Gateway) as server:
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env=dict(os.environ,ANTHROPIC_BASE_URL="http://127.0.0.1:"+str(server.server_port),
                 ANTHROPIC_AUTH_TOKEN=auth,ENABLE_TOOL_SEARCH="false",DISABLE_AUTOUPDATER="1")
        args=["/tool/claude","-p","Run the registered local C1 protocol test.","--model","eaief-protocol-fixture",
              "--mcp-config",str(config),"--strict-mcp-config","--tools","","--allowedTools","mcp__eaief__capabilities,mcp__eaief__invoke",
              "--permission-mode","dontAsk","--no-session-persistence","--output-format","json"]
        cli=subprocess.run(args,env=env,text=True,capture_output=True,timeout=65)
        server.shutdown()
    print(dump(dict(version=subprocess.check_output(["/tool/claude","--version"],text=True).strip(),uid=os.getuid(),
        routes=Path("/proc/net/route").read_text(),code=cli.returncode,stdout=cli.stdout,stderr=cli.stderr,
        protocol=observations,credential_persisted=False)))


if __name__=="__main__":
    main()
