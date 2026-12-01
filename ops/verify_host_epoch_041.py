"""Compare capabilities actually returned on two transports with the receiver and origin records."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent/"remediation-041/host-epoch"
OPERATIONS = ["project_context", "resume_task", "read_operation", "handoff_task"]


def responses(out, phase, client_name, expected):
    client = read(out/phase/"client.json")
    assert client["uid"] == 61342 and len(client["routes"].splitlines()) == 1
    wire = read(out/phase/"mcp-wire.json")
    [requests] = [name for name in wire if name.endswith(".req")]
    sent = wire[requests]
    [info] = [r["params"]["clientInfo"] for r in sent if r.get("method") == "initialize"]
    assert info["name"] == client_name
    calls = [r for r in sent if r.get("method") == "tools/call"]
    assert [r["params"]["arguments"].get("operation", r["params"]["name"]) for r in calls] == expected
    replies = {r["id"]: r["result"] for r in wire[requests[:-4]+".res"] if "result" in r}
    raw = [replies[r["id"]] for r in calls]
    assert all(not r.get("isError", False) for r in raw)
    if client_name == "codex-mcp-client":
        assert client["client"].endswith("0.172.0")
        consumed = [r["result"] for r in client["transcript"] if r["request"]["method"]=="mcpServer/tool/call"]
        assert [r["content"] for r in consumed] == [r["content"] for r in raw]
    else:
        assert client["version"]=="2.1.273 (Claude Code)" and client["code"]==0
        assert len(client["protocol"][-1]["received"])==len(calls) and all(not x["error"] for x in client["protocol"][-1]["received"])
    return [json.loads(r["content"][0]["text"]) for r in raw]


def verify(attempt):
    out = AREA/attempt
    seal = ref(out/"end.json")
    batch = read(checked(seal))
    assert batch["code"] == 0
    registration = read(checked(batch["registration"]))
    assert registration["verifier"] == ref(Path(__file__).resolve())
    for pin in [*batch["raw"], *registration["drivers"].values(), registration["client"], registration["program"],
                registration["candidate"], registration["ledger"], registration["parent"], registration["supply"]]:
        checked(pin)
    sent = responses(out,"initial","claude-code",["capabilities",*OPERATIONS])
    [existing] = responses(out,"existing","codex-mcp-client",["capabilities"])
    before, readback, after = responses(out,"renewed","codex-mcp-client",["capabilities","read_operation","capabilities"])
    actual = read(out/"core.json")
    broad = dict.fromkeys(OPERATIONS, "unmeasured")
    narrow = dict.fromkeys(["project_context","read_operation"], "unmeasured")
    for response, gen, statuses in [(sent[0],1,broad),(existing,1,dict.fromkeys(OPERATIONS,"available")),
            (actual["http_before"],1,broad), (before,2,narrow), (after,2,dict(narrow,read_operation="available")),
            (actual["http_after"],2,narrow)]:
        assert response == dict(code=200,body=dict(version="reference/1", generation=gen, mode="C1", usage="unobservable",
            principal=dict(tenant="site_east",actor="agent-one",role="requester"),operations=statuses))
    assert readback == dict(code=200,body=dict(status="observed",projection={"operation_state":"verified"}))
    assert actual["probes"] == [[1,k,"mcp"] for k in sorted(OPERATIONS)] + [[2,"read_operation","mcp"]]
    assert actual["audit"] == [[1,k,"mcp","sent" if k=="handoff_task" else "observed"] for k in OPERATIONS]+[[2,"read_operation","mcp","observed"]]
    delivery = sent[-1]["body"]["delivery_id"]
    assert actual["deliveries"] == [[delivery,{"approved_value":5,"delivery_id":delivery}]]
    assert len(actual["http_trace"])==11 and all(r["status"]==200 for r in actual["http_trace"])
    assert [r["transport"] for r in actual["http_trace"]].count("http")==2
    return immutable(out/"independent-review.json",dict(program=registration["verifier"],native=seal,scope="Local fixture account on product 024. Client process boundaries, product grant generations and transport have distinct capability state; vendor billing and remote policy epochs are unobserved.",
        initial_measured=0,same_generation_other_client=4,renewed_measured_before=0,renewed_measured_after=1,
        renewed_permitted=sorted(narrow),plain_http_measured_before=0,plain_http_measured_after=0,
        receiver_deliveries=1,product_audits=5))


if __name__=="__main__":
    print(verify(sys.argv[1]))
