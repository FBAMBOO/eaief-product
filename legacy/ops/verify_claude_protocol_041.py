"""Check each C1 result from the actual local client against MCP, core and receiver evidence."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041/claude-protocol"


def verify(attempt):
    out=AREA/attempt
    end=ref(out/"end.json")
    run=read(checked(end))
    plan=read(checked(run["registration"]))
    assert plan["verifier"]==ref(Path(__file__).resolve()) and all(checked(x) for x in run["raw"])
    for k in ("guest","stdio","jail","transport","candidate","ledger","assets"):
        checked(plan[k])
    if run["code"] or not (out/"core.json").is_file():
        return immutable(out/"review.json",dict(program=plan["verifier"],execution=end,qualified=False,reason="No complete core and client transcript"))
    client=read(out/"channel/client.json")
    core=read(out/"core.json")
    traffic=read(out/"channel/mcp-wire.json")
    messages=[row for k,group in traffic.items() if k.endswith(".req") for row in group]
    handshakes=[r["params"]["clientInfo"] for r in messages if r.get("method")=="initialize"]
    calls=[r["params"] for r in messages if r.get("method")=="tools/call"]
    operations=["project_context","resume_task","read_operation","handoff_task"]
    actual=[p["arguments"]["operation"] for p in calls if p["name"]=="invoke"]
    responses=client["protocol"]
    checks=dict(cli=client["version"].startswith("2.1.273") and client["uid"]==61342 and client["code"]==0,
                isolated=len(client["routes"].strip().splitlines())==1,
                handshake=any(x["version"]=="2.1.273" for x in handshakes),
                offered=any(r.get("method")=="tools/list" for r in messages),
                tools=[p["name"] for p in calls]==["capabilities",*(["invoke"]*4)] and actual==operations,
                policy=[r[1:4] for r in core["audit"]]==[[op,"mcp","observed" if i<3 else "sent"] for i,op in enumerate(operations)],
                receiver=len(core["receiver"])==1 and core["receiver"][0][1]=="agent-two",
                http=[s["status"] for s in core["trace"]]==[200]*5,
                completed=[s["step"] for s in responses]==list(range(6)) and len(responses[-1]["received"])==5
                          and all(not r["error"] for r in responses[-1]["received"]))
    return immutable(out/"review.json",dict(program=plan["verifier"],execution=end,qualified=all(checks.values()),criteria=checks,
        operations=actual,actual_mcp_calls=len(calls),clients=handshakes,core_audit=core["audit"],recipient_receipts=len(core["receiver"]),
        scope="Claude Code 2.1.273, synthetic principal and loopback protocol fixture only. No hosted model call or hosted account qualification."))


if __name__=="__main__":
    print(verify(sys.argv[1]))
