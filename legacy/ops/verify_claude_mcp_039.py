"""Verify both independent, model-free Claude Code MCP health connections from raw peer traffic."""
from pathlib import Path

from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-039/claude-mcp/run/001"


def verify():
    end=ref(RUN/"end.json");execution=read(checked(end))
    registration=execution["registration"];plan=read(checked(registration))
    assert plan["oracle"]==ref(SELF) and plan["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip")
    for pin in [plan[k] for k in ("guest","jail","stdio","driver","transport","supply","authority","ledger","dataset")]+execution["raw"]:
        checked(pin)
    supply=read(checked(plan["supply"]))["components"]
    assert all(supply[k]["sha256"]==v for k,v in plan["components"].items())
    raw=read(RUN/"discovery/client.json");rows=raw["commands"]
    assert raw["uid"]==61342 and len(raw["routes"].strip().splitlines())==1
    assert len(rows)==4 and [row["code"] for row in rows]==[0,0,0,0]
    assert rows[0]["args"]==["--version"] and "2.1.273" in rows[0]["stdout"]
    assert rows[1]["args"][:7]==["mcp","add","--scope","local","--transport","stdio","eaief"]
    assert [r["args"] for r in rows[2:]]==[["mcp","list"],["mcp","get","eaief"]]
    for r in rows[2:]:
        text=r["stdout"].lower()
        assert "eaief" in text and "connected" in text and "disconnected" not in text
    wire=read(RUN/"discovery/mcp-wire.json");peers=[]
    keys=sorted(k for k in wire if k.endswith(".req"))
    assert len(keys)==2 and len(wire)==4
    for k in keys:
        requests=wire[k]
        responses={r["id"]:r["result"] for r in wire[k.replace(".req",".res")]}
        [init]=[r for r in requests if r["method"]=="initialize"]
        peer=init["params"]["clientInfo"]
        assert "claude" in peer["name"].lower() and peer["version"]=="2.1.273"
        response=responses[init["id"]]
        assert response["serverInfo"]=={"name":"EAIEF local reference","version":"1.30.0"}
        assert "tools" in response["capabilities"] and "tools/call" not in [r["method"] for r in requests]
        offered=[]
        for r in requests:
            if r["method"]=="tools/list":
                offered=[tool["name"] for tool in responses[r["id"]]["tools"]]
                assert set(offered)=={"capabilities","invoke"}
        peers.append(dict(client=peer,server=response["serverInfo"],protocol=response["protocolVersion"],
                          methods=[r["method"] for r in requests],observed_tools=offered))
    origin=read(RUN/"core.json");window=origin["window"]
    assert origin["trace"]==origin["audit"]==origin["recipient_rows"]==[]
    assert execution["started"]<=window["started"]<=window["ended"]<=execution["ended"]
    proof=immutable(RUN/"independent-review.json",dict(program=ref(SELF),subject=plan["candidate"],registration=registration,
        execution=end,window=window,peers=peers,native_health_commands=["mcp list","mcp get eaief"],
        business_calls=0,model_turns=0,delivery_rows=0,
        scope="Genuine Claude Code local CLI service discovery and health. The original benchmark and per-operation vendor capabilities retain separate qualification."))
    return finish("claude-mcp-039",SELF,registration,end,[("W11-T03","PARTIAL",
        "Two separate Claude Code 2.1.273 health commands negotiated MCP with the 024 server. Native peer identities, status and negotiated capabilities were verified from separate streams. No model or business operation was invoked.",proof)],
        plan["dataset"],[proof,*execution["raw"]],execution["started"],execution["ended"],[end],
        "Isolated Linux user and network namespace with an explicitly paired stdio relay to the synthetic 024 product service.")


if __name__=="__main__":
    print(verify())
