"""Independently score each AC07 system case from reservations, checkpoints and query witnesses."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,ref,read,checked,canonical,save
from reference_dispatch import requirements

def verify():
    folder=OUT.parent/"evaluation/W12-A07-016-r2/checkpoint"
    reg,end=ref(folder/"protocol.json"),ref(folder/"result.json")
    p,r=read(checked(reg)),read(checked(end));assert r["protocol"]==reg and p["candidate"]==read(OUT/"installed-reference.json")["candidate"]
    base=read(checked(p["base"]));assert base["candidate"]==p["candidate"]
    graph={v["id"]:v for v in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    raw=[];reports={};times=[]
    primaries={"T-AC07-P":"gate-observations","T-AC07-N":"race","T-AC07-R":"crash"}
    for entry in r["rows"]:
        target,primary=entry["target"],entry["primary"];assert primaries[target]==primary
        ledger,op=read(checked(entry["raw"])),read(checked(entry["operation"]))
        assert op["code"]==0 and p["registered_at"]<=op["start"]<=op["end"]
        raw.extend([entry["raw"],entry["operation"]]);times.append((op["start"],op["end"]))
        original=ref(folder.parent/(target+"-1")/"native.json");original_trace=read(checked(original));raw.append(original)
        db=ledger["wallet"][primary]
        only,=db["reservations"];info=only["details"]
        assert only["key"][6:9]==["catalog-A","definition",["metadata"]] and info["reserved"]["calls"]==1
        cp=db["checkpoints"]; assert all(v["result"]["receipt"]==v["receipt"] and v["result"]["used"]["calls"]==1 and v["result"]["outcome"]=="blocked" and v["result"]["unresolved"]==["G1:probe_source"] for v in cp)
        assert [v["sequence"] for v in cp]==list(range(1,len(cp)+1))
        if target.endswith("R"):
            assert len(cp)==1 and info["state"]=="reserved" and cp[0]["result"]["reason"]=="repeat" and not cp[0]["result"]["reads"]
            assert ledger["witness"][primary]==["source-metadata-query"] and original_trace["process_budget_race"]["pre_settlement_death"]["exit"]==23
            finding="Worker exited 23 before settlement. One durable reservation remains, one source-observed query, one blocked recovery checkpoint on the same key; no new read, spend or falsely completed task."
        else:
            assert info["state"]=="settled" and info["observed"]==info["reserved"]
            assert [v["result"]["reason"] for v in cp]==["deadline","repeat"] and cp[0]["receipt"]==cp[1]["receipt"]
            assert len(cp[0]["result"]["reads"])==1 and not cp[1]["result"]["reads"] and cp[0]["result"]["ticks"]==1
            if target.endswith("N"):
                assert ledger["witness"][primary]==["source-metadata-query"] and len(original_trace["process_budget_race"]["race"])==2
                finding="Two isolated workers sought the last budget unit; one unique durable reservation, one settled native read and one source-side witness. The other caller stopped blocked on the repeated key, without a duplicate read or charge."
            else:
                assert original_trace["discovery"][0]["reads"]==cp[0]["result"]["reads"] and original_trace["discovery"][1]["reads"]==[]
                finding="Unavailable metadata, one charged catalog-A/definition call stopped at the deadline after one tick. Repeated call was blocked without an additional read or debit; both checkpoints persist and record the outstanding hard gate."
        node="SYS-"+target
        bounds={"target_and_scope_bound":"Exact 016-r2 subject, named synthetic tenant/actor/scope and per-case dedicated invocation.",
                "actual_execution":"Process timestamps and exit verified against captured native invocations.",
                "independent_oracle":"Compared wallet rows, retained checkpoints and actual query observations against case-specific preregistered expectations.",
                "independent_review":"Disjoint program recalculated this case from ledger entries and native trace.",
                "all_applicable_original_thresholds":finding,"raw_observations":"Dated raw ledger and native source observations referenced by SHA-256.",
                "reproducible_trace":"Original framed trial and separate ordinal checkpoint evidence can be independently reread."}
        gates=graph[node]["detail"]["evidence_gate"]
        criteria={"assertions":finding,**{"evidence_gate/"+str(i):bounds[v] for i,v in enumerate(gates)}}
        assert set(criteria)==set(requirements(graph[node]))
        reports[node]=dict(status="PASS",criteria=criteria,criterion_sha256=canonical(graph[node]),requirements={k:dict(status="PASS",finding=v,evidence=entry["raw"]) for k,v in criteria.items()})
    assert set(reports)=={"SYS-"+k for k in primaries}
    # The race instruments the actual native catalog query. It establishes the oracle across the shared budget and source receiver.
    summary="All three scoped cases independently verified from separate fresh processes. Repeated keys and exhausted budgets stopped. One physical query in each race and crash witness reconciled to one reservation; restored checkpoint remained blocked on unresolved G1. The exercised stop/recovery conditions satisfy AC07's baseline oracle."
    sign="SIGN-AC07"
    assert graph[sign]["detail"]["system_cases"]==list(primaries)
    reports[sign]=dict(status="PASS",criteria={"detail":summary},criterion_sha256=canonical(graph[sign]),requirements={"detail":dict(status="PASS",finding=summary,evidence=end)})
    return save("ac07-system-016-r2",dict(revision=base["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=reports,
        run_binding=dict(candidate=p["candidate"],dataset=base["standard"],runner=p["driver"],raw=raw+[p["base"]],
            registered_at=p["registered_at"],started_at=min(b for b,e in times),ended_at=max(e for b,e in times),window_sources=[reg,end,*[x["operation"] for x in r["rows"]]],
            isolation=base["environment"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
