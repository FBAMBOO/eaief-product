"""Reconcile the synthetic handoff recipient, returned delivery ID, and receiver's TLS peer digest."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_claude_protocol_041 import AREA, verify as initial_review
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable
from system_choice_regression_025 import stamp


def register():
    old=ref(AREA/"002/review.json")
    first=read(checked(old))
    assert [k for k,v in first["criteria"].items() if not v]==["receiver"]
    path=AREA/"receiver-comparison.json"
    return immutable(path,dict(program=ref(Path(__file__).resolve()),previous=old,
        existing_receiver_check=ref(OUT.parent.parents[2]/"ops/verify_codex_mcp_039.py"),
        registered=read(path)["registered"] if path.exists() else stamp(),fresh_attempt="003",
        rule="The MCP call must name agent-two. Its successful delivery_id must equal the sole independent SQLite receiver row ID. The peer column is the transport certificate digest (64 lowercase hex), not an agent name. Retain every initial client, isolation, policy and host test."))


def verify():
    plan=ref(AREA/"receiver-comparison.json")
    config=read(checked(plan))
    assert config["program"]==ref(Path(__file__).resolve())
    out=AREA/config["fresh_attempt"]
    end=read(out/"end.json")
    assert config["registered"]<end["started"]<=end["finished"]
    first=initial_review(config["fresh_attempt"])
    result=read(checked(first))
    assert [k for k,v in result["criteria"].items() if not v]==["receiver"]
    wire=read(out/"channel/mcp-wire.json")
    pairs=[]
    for key,requests in wire.items():
        if key.endswith(".req"):
            replies={r["id"]:r["result"] for r in wire[key[:-4]+".res"] if "result" in r}
            for request in requests:
                if request.get("method")=="tools/call" and request["params"]["arguments"].get("operation")=="handoff_task":
                    pairs.append((request["params"]["arguments"]["arguments"],replies[request["id"]]))
    [(request,response)]=pairs
    assert request["recipient"]=="agent-two" and response["isError"] is False
    native=json.loads(response["content"][0]["text"])
    [(delivery,peer)]=read(out/"core.json")["receiver"]
    assert native=={"code":200,"body":{"status":"sent","delivery_id":delivery}}
    assert re.fullmatch("[a-f0-9]{64}",peer)
    return immutable(out/"receiver-review.json",dict(program=config["program"],protocol=plan,execution=ref(out/"end.json"),
        initial_review=first,prior_readback=config["previous"],operations=result["operations"],actual_mcp_calls=result["actual_mcp_calls"],
        recipient=request["recipient"],delivery_id=delivery,peer_certificate_digest=peer,receiver_qualified=True,
        scope="True local Claude Code client operations in an offline network namespace with fixed protocol inputs. The CLI's usage/cost output is based on synthetic gateway counters. There was no hosted model or billed request."))


if __name__=="__main__":
    print(register() if sys.argv[1:]==["register"] else verify())
