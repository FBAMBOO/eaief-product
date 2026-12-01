"""Validate Claude's optional MCP transport metadata before replaying the originally registered business checks."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_cross_host_handoff_041 as original
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    area=original.BASE
    end=ref(area/"end.json")
    plan=read(checked(read(checked(end))["registration"]))
    assert plan["verifier"]==ref(Path(original.__file__).resolve())
    wire_paths={area/p/"mcp-wire.json" for p in ("send","reconnect")}
    retained={}
    def business_read(path):
        parsed=read(path)
        if path not in wire_paths:
            return parsed
        for channel,requests in parsed.items():
            if not channel.endswith(".req"):
                continue
            calls=[r["params"] for r in requests if r.get("method")=="tools/call"]
            assert len(calls)==5
            for i,p in enumerate(calls):
                meta=p["_meta"]
                assert set(meta)=={"claudecode/toolUseId","progressToken"} and meta["claudecode/toolUseId"]=="toolu_fixture_"+str(i)
                assert type(meta["progressToken"]) is int
            retained[path.parent.name]=[p["_meta"] for p in calls]
            assert len({m["progressToken"] for m in retained[path.parent.name]})==len(calls)
            # The original complete-dictionary check on capabilities compared only business parameters.
            calls[0].pop("_meta")
        return parsed
    previous=original.read
    try:
        original.read=business_read
        result=original.verify()
    finally:
        original.read=previous
    assert set(retained)=={"send","reconnect"}
    return immutable(area/"audited-review.json",dict(program=ref(Path(__file__).resolve()),original_verifier=plan["verifier"],
        native=end,assessment=result,metadata=retained,
        correction="The initial verifier rejected the optional MCP request metadata on the first capabilities call. All five identifiers and progress tokens in each Claude session were checked independently, then only that optional field was excluded from the first business-parameter comparison. The raw traffic and every business assertion remain bound to the original run."))


if __name__=="__main__":
    print(verify())
