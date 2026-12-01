"""Assess AC11/15/16 by their original conditions, including version-specific negative and restore tests."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save

def verify():
    original=OUT.parent/"acceptance/knowledge/run-001";src=OUT.parent/"acceptance/source/run-001";purpose=OUT.parent/"acceptance/purpose-restore/run-001";stage=OUT.parent/"evaluation/W12-A15-N-016-r2"
    reg,end=ref(purpose/"registration.json"),ref(purpose/"end.json");p,e=read(checked(reg)),read(checked(end))
    ip=read(stage/"protocol.json");run=read(stage/"execution.json");s=read(stage/"result.json")
    assert s["raw"]==ref(stage/"raw.json") and s["execution"]==ref(stage/"execution.json") and ip["candidate"]==p["candidate"]
    links=e["raw"]+[ref(stage/n) for n in ("protocol.json","execution.json","raw.json","result.json")]+[ref(src/"raw/checks.json"),ref(original/"raw/checks.json")]
    q=read(original/"raw/checks.json");assert len(q)==333 and all(t["actual"]==t["expected"] and t["passed"] for t in q)
    vals={(t["case"],t["test"]):t["actual"] for t in q};show=read(stage/"raw.json"); events={v["test"]:v for v in show["events"]}
    assert len(events)==16 and (show["cache_before"],show["cache_after"])==(1,0)
    for v in events.values():
        assert v["expected"]==v["actual"] and (v["actual"]!="denied" or v["before"]==v["after"])
    for key,why in (("use-R1-approval-on-R2","ATTESTATION"),("author-on-valid-publish-edge","AUTHORITY"),("publisher-with-prior-epoch-R2","STALE_POLICY")):
        assert events[key]["reason"]==why
    assert [(v["revision"],v["actor"]) for v in show["final_history"] if v["state"]=="active"]==[(1,"publisher")]
    assert run["code"]==0 and ip["registered_at"]<=run["start"]<=run["end"] and all(checked(f) for f in links)
    physical=read(purpose/"native.json")
    assert physical["removed_source_rows"]==1 and physical["restored"]==physical["physical_rows"]==0 and physical["initial"]==physical["after"]
    disclosed,=physical["after"];assert disclosed["scope"][-1]=="research" and physical["requested_scope"][-1]=="staffing" and disclosed["received_at"]<physical["fixture_time"]
    assert len(physical["refusals"])==4 and all(physical["refusals"].values())
    reference=ref(original/"raw/checks.json");sr=ref(src/"raw/checks.json")
    sf=[i for i in read(checked(sr)) if i["case"]=="T-AC11-R"];assert len(sf)==11 and all(i["actual"]==i["expected"] and i["passed"] for i in sf)
    cases={}
    for n in ("11","15","16"):
        for suffix in "PNR":
            id="T-AC"+n+"-"+suffix
            assert vals[id,"withdraw current publication"]==6 and vals[id,"old snapshot remains unavailable"] and vals[id,"reopened prior backup admits zero withdrawn rows for this record"]==0
            assert vals[id,"authority has retained withdrawal state"]=="revoked" and vals[id,"document expiry prevents new use in the independent tenant"]
    cases["11"]=[("PARTIAL","Two synthetic tenant caches were isolated, prior R1 unavailable and historical recipient access restricted. This focused evidence does not exercise the wider cross-module principal/resource/operation matrix with complete source/publish/network logs.",reference),
                 ("PARTIAL","Component tests and denial records retained. The full original listed role/source/publication/egress combinations have not been reconciled in this run.",reference),
                 ("PASS","Ordinary warm source page, old cursor and SSE subscription checked after withdrawal. Source audit, prior native cache reads, actual subscription exit and metadata-only denial agreed; unauthorized observer received no rows.",sr)]
    cases["15"]=[("PASS","Inert candidate, distinct independent validator and business approver, controlled publication, source-checked reads, withdrawal and blocked re-evaluation of the previously consuming task.",reference),
                 ("PASS","Fresh R1 approval reused on R2 refused ATTESTATION; author on otherwise valid publish edge refused AUTHORITY; valid publisher using stale epoch refused STALE_POLICY. Six denied rows left history unchanged, only R1 legitimately active and withdrawn source backup reopened with zero rows.",ref(stage/"raw.json")),
                 ("PASS","After revocation, earlier index/cache/backup admitted zero source rows. Neighbor still authorized for its own exact content, source history retained revoked state.",reference)]
    cases["16"]=[("PASS","Two tenants had distinct authorized search and workflow content. Inactive data denied prior to use; expiry and withdrawal stopped new local reads and recipient writes, historical disclosures visible only to authorized metadata role.",reference),
                 ("PASS","Unauthorized purpose denied before recipient write, source-deleted copy unavailable after cold restoration, original recipient disclosure remained individually recorded, earlier snapshots did not resurrect withdrawn data.",ref(purpose/"native.json")),
                 ("PASS","One actual prior disclosure remained exactly equal in digest, recipient, purpose and time; source claim physically removed, purpose changed, cold restore found zero eligible entries and recipient received zero new sends.",ref(purpose/"native.json"))]
    graph={x["id"]:x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for n,cells in cases.items():
        for suffix,(state,text,support) in zip("PNR",cells):classify(nodes,graph,"SYS-T-AC"+n+"-"+suffix,state,text,support)
        state="PASS" if all(cell[0]=="PASS" for cell in cells) else "PARTIAL"
        for id in ("W12-A"+n,"SIGN-AC"+n):classify(nodes,graph,id,state," ".join(c[1] for c in cells),cells[-1][2])
    return save("knowledge-cases-016-r2",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
       run_binding=dict(candidate=p["candidate"],dataset=p["cards"],runner=p["runner"],raw=links,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
