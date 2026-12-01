"""Check the six original business approval and recovery cases against 024 native observations."""
from collections import Counter
from pathlib import Path
import sys
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_order_cases import pin
from verify_system_acceptance_common import ROOT,OUT,ref,checked,read,save,classify


def verify(group):
    num={"orders":"12","recovery":"13"}[group]
    folder=OUT.parent/"release-024/engineering-and-actions/run-001"/("AC-"+num)
    reg,end=ref(folder.parent/"registration.json"),ref(folder/"end.json")
    plan,run=read(checked(reg)),read(checked(end))
    release=read(OUT/"installed-reference-024.json")
    assert release["candidate"]==plan["candidate"] and run["registration"]==reg and run["exit"]==0
    assert plan["registered_at"]<=run["started_at"]<=run["ended_at"]<=plan["until"]
    prior=OUT.parent/"acceptance"/group/"run-001"
    assert ref(ROOT/("tests/system/acceptance/AC-"+num+"/run.py")) in plan["assets"].values()
    for el in [*plan["assets"].values(),*run["raw"]]:
        checked(el)
    standard=read(prior/"raw/checks.json")
    rows=read(folder/"raw/checks.json")
    signature=lambda row:(row["case"],row["test"])
    assert Counter(map(signature,standard))==Counter(map(signature,rows))
    assert rows and all(row["passed"] and row["actual"]==row["expected"] for row in rows)
    native=ref(folder/"raw/cases.json")
    cases=read(checked(native))
    sites=read(folder/"raw/isolation.json")
    assert len({s["source_system_id"] for s in sites.values()})==3 and set(sites)==set(cases)
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    for key,data in cases.items():
        contracts=sites[key]["business_contracts"]
        assert contracts and key in {"T-AC"+num+"-"+s for s in "PNR"}
        for name,c in contracts.items():
            q=c["request"]; approval=c["native_approval"]
            assert q["intent"]==name and q["plan_sha256"]==pin(c["action"])==c["source_plan_sha256"]
            assert approval["body"]["request_sha256"]==pin(q) and approval["body"]["validator_sha256"]==pin(c["validation"])
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(c["native_public_key"])).verify(bytes.fromhex(approval["signature"]),rfc8785.dumps(approval["body"]))
            draft,grant=c["draft_request"],c["draft_approval"]
            assert len(set(c["draft_public_keys"].values()))==3
            for role,doc in {"requester":draft,"approver":grant,"executor":{"request":pin(draft),"approval":pin(grant)}}.items():
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(c["draft_public_keys"][role])).verify(bytes.fromhex(c["draft_signatures"][role]),rfc8785.dumps(doc))
        if group=="orders":
            observation={"P":lambda:data["after"],"N":lambda:data["unknown_reconciliation"]["after_readback"],"R":lambda:data["successful"]}[key[-1]]()
        else:
            observation={"P":lambda:data["after_commit"]["source"],"N":lambda:data["source"],"R":lambda:data["source_after_withdrawal"]}[key[-1]]()
        receipt,=observation["receipts"]
        c=contracts[receipt[0]];q=c["request"]
        assert observation["read_only"]=="on" and observation["role"]=="m11_observe" and observation["target"]==q["target"]
        assert receipt==[q["intent"],q["operation"],pin(q),pin(c["native_approval"]["body"]),0,q["value"],q["revision"]+1]
        assert observation["state"][:2]==receipt[-2:]
        count=sum(row["case"]==key for row in rows)
        assert count
        classify(nodes,graph,"SYS-"+key,"PASS",f"{count} original product expectations compared to observations; independently verified signed orders and the target's sole physical effect.",native)
    for key in ("W12-A"+num,"SIGN-AC"+num):
        classify(nodes,graph,key,"PASS",f"All {len(rows)} original checks across three isolated source instances, including rejected transitions and recovery. Verified target, signatures and exactly one selected durable receipt in each case.",native)
    return save("orders-024-"+group,dict(revision=plan["revision"],candidate_sha256=release["baseline"],registration=reg,execution=end,
        recalculator=ref(Path(__file__).resolve()),nodes=nodes,run_binding=dict(candidate=plan["candidate"],dataset=plan["definition"],runner=plan["runner"],
        raw=run["raw"]+[native,ref(folder/"raw/isolation.json"),ref(folder/"raw/checks.json")],registered_at=plan["registered_at"],
        started_at=run["started_at"],ended_at=run["ended_at"],window_sources=[reg,end],isolation="024 synthetic local source and receiver, three ordinary isolated instances.",data_origin="SYNTHETIC")))

if __name__=="__main__":
    print(verify(sys.argv[1]))
