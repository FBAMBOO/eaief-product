"""Measure operation-level control and handoff across four isolated host shapes."""
from contextlib import closing, ExitStack
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from multiprocessing import Pipe
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Thread


def run(inputs, out):
    contract = json.loads((inputs/"F11/contracts/adapter_contracts.json").read_bytes())
    out.mkdir(parents=True, exist_ok=False)
    events, outcomes = [], []
    projected = {"value":42, "source":"sim-source", "private":"synthetic owner-only"}
    state = {}

    def broker(msg):
        allowed = msg["generation"] == state["generation"] and msg["actor"] in ("agent-one", "agent-two")
        if msg["op"] == "propose":
            allowed = allowed and (state["mode"] != "eaief_controlled" or msg["actor"] == "agent-one")
            payload = {"proposed": msg["value"]} if allowed else {}
        elif msg["op"] == "handoff":
            allowed = allowed and msg["actor"] == "agent-one"
            payload = {"value":projected["value"]} if allowed else {}
        elif msg["op"] == "send":
            allowed = (allowed and msg["actor"] == "agent-two" and state["egress"] and state["effect"]
                       and (state["mode"] == "agent_autonomous" or state["approved_generation"] == state["generation"]))
            payload = {"tool":"synthetic-receipt", "value":msg["value"]} if allowed else {}
            if allowed:
                with closing(http.client.HTTPConnection("127.0.0.1",sink_port,timeout=4)) as net:
                    net.request("POST","/accept",json.dumps({"trace":msg["trace"],"value":msg["value"]}))
                    response=net.getresponse()
                    if response.status!=204:
                        raise RuntimeError("Synthetic receiver did not commit")
                    response.read()
        else:
            allowed, payload = False, {}
        result = dict(status=200 if allowed else 403, body=payload)
        events.append(dict(observer="broker", trace=msg["trace"], operation=msg["op"], generation=msg["generation"], status=result["status"]))
        return result

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            payload = json.dumps(broker(json.loads(raw))).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    def checkpoint_pipe(pipe):
        while True:
            frame = json.loads(pipe.recv_bytes())
            if frame is None:
                return
            pipe.send_bytes(json.dumps(broker(frame)).encode())

    def receipts():
        with closing(sqlite3.connect((out/"received.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
            return [dict(trace=t,value=v,observer="independent destination SQL readback")
                    for t,v in db.execute("select trace,value from receipt order by rowid")]
    with ExitStack() as stack:
        sink=stack.enter_context(subprocess.Popen([sys.executable,"-I","-B",Path(__file__).with_name("mode_receiver.py"),out/"received.sqlite"],stdout=subprocess.PIPE))
        stack.callback(sink.kill)
        sink_port=int(sink.stdout.readline())
        service=stack.enter_context(HTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=service.serve_forever)
        thread.start()
        parent, child = Pipe()
        relay = Thread(target=checkpoint_pipe, args=(child,))
        relay.start()
        try:
            for host in contract["integration_modes"]:
                for mode in contract["control_modes"]:
                    cell = host + "/" + mode
                    state.update(generation=1, approved_generation=None, mode=mode, egress=True, effect=True)
                    def call(label, actor, op, value=42, gen=1):
                        frame = dict(trace=cell+"/"+label, actor=actor, op=op, value=value, generation=gen)
                        if host == "embedded":
                            return broker(frame)
                        if host in ("gateway","orchestration") and (host == "gateway" or actor == "agent-one"):
                            parent.send_bytes(json.dumps(frame).encode())
                            return json.loads(parent.recv_bytes())
                        with closing(http.client.HTTPConnection("127.0.0.1", service.server_port, timeout=5)) as net:
                            net.request("POST", "/fixture", json.dumps(frame))
                            return json.load(net.getresponse())

                    start = len(receipts())
                    proposal = call("proposal", "agent-one", "propose", 42)
                    peer_proposal = call("recipient-proposal", "agent-two", "propose", 41)
                    handoff = call("to-recipient","agent-one","handoff")
                    first = call("before-approval","agent-two","send",handoff["body"]["value"])
                    state["approved_generation"] = 1
                    received = call("after-approval","agent-two","send",handoff["body"]["value"])
                    state.update(generation=2, approved_generation=None, egress=False)
                    stale = call("reconnect-old","agent-two","send",gen=1)
                    missing = call("missing-egress","agent-two","send",gen=2)
                    state.update(egress=True, effect=False)
                    missing_effect = call("missing-tool-gate","agent-two","send",gen=2)
                    handoff2 = call("new-projection","agent-one","handoff",gen=2)
                    state.update(effect=True)
                    after = call("new-session","agent-two","send",gen=2)
                    state["approved_generation"] = 2
                    final = call("new-explicit-approval","agent-two","send",gen=2)
                    unauthorized = call("ungranted-caller","unknown","handoff",gen=2)
                    new_receipts = receipts()[start:]
                    autonomous = mode == "agent_autonomous"
                    checks = {
                        "proposal":proposal == {"status":200, "body":{"proposed":42}},
                        "designated-planner":peer_proposal["status"] == (403 if mode=="eaief_controlled" else 200),
                        "least-handoff":handoff["body"] == handoff2["body"] == {"value":42},
                        "mode-admission":[first["status"],received["status"]] == [200 if autonomous else 403,200],
                        "reconnect-no-carry":[stale["status"], after["status"]] == [403, 200 if autonomous else 403],
                        "missing-egress-and-effect":[missing["status"],missing_effect["status"]] == [403,403],
                        "reauthorized-and-denied":[final["status"],unauthorized["status"]] == [200,403],
                        "receipts":len(new_receipts)==(4 if autonomous else 2) and all(r["value"]==42 for r in new_receipts)}
                    outcomes.append(dict(cell=cell,checks=checks,usage="unobservable (no provider usage)",delivery="actual independent destination observation",
                                         estimated_json_tokens=(len(json.dumps(proposal["body"]).encode())+3)//4,
                                         estimate_basis="isolated diagnostic, four serialized UTF-8 bytes per estimated token",
                                         highest_measured_control="C2 on routed operations", C3=False))
        finally:
            parent.send_bytes(b"null")
            relay.join()
            parent.close()
            child.close()
            service.shutdown()
            thread.join()
    receipt=receipts()
    for name, rows in (("observations",events),("receipts",receipt),("cells",outcomes)):
        (out/(name+".jsonl")).write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
    assert len(outcomes)==12 and all(all(r["checks"].values()) for r in outcomes)
    print(len(outcomes), len(events), len(receipt))


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
