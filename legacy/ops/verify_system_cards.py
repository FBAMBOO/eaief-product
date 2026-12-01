"""Independently evaluate reference-case traces and AC-07's three scoped runs."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import json
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,ref,read,checked,digest,canonical,save
from reference_dispatch import requirements

def case(folder):
    obs=read(folder/"observations.json"); frozen=read(folder/"frozen.json")["case"]; oracle=frozen["steps"]
    assert len(obs)==len(oracle)==21
    assert all(row["step"]==step["run_id"]==f"RUN-{i:02}" and row["expected"]==step["expected_artifact_or_state"] and row["observed"] for i,(row,step) in enumerate(zip(obs,oracle),1))
    r=[None]+[x["observed"] for x in obs];id=frozen["id"]
    assert r[1]["id"]==r[2]["task_id"]==r[3]["task_id"]==id and r[1]["state"]=="ready" and r[2]["environment"]=="SIM"
    assert r[2]["original_prompt"]==oracle[0]["expected_artifact_or_state"]==r[3]["goal"]
    assert r[5]["decision"]==r[11]["initial"]["decision"]=="Blocked" and r[11]["current"]["decision"]=="Ready"
    assert r[7]["routes"] and r[7]["budget"] and r[7]["stop_conditions"] and r[7]["task_id"]==id
    assert all(x["tenant"]==r[2]["tenant"] and x["revision"]>=1 for x in r[8])
    assert r[12]["tools"]==r[13]["tools"] and r[12]["receipt"]==r[13]["receipt"] and r[12]["receipt"]["body_sha256"]==r[12]["receiver"]["sha256"]
    assert r[12]["reference"]["revision"]==1 and r[18]["revised"]["reference"]["revision"]==2 and r[18]["prior_invalidated"]["error"]=="PermissionError"
    assert r[21]["history"]==[[1,"raw"],[2,"candidate"]] and r[21]["reader"]["error"]=="PermissionError" and r[21]["owner"]
    if id=="CASE-01":
        assert r[4]["window"]==[1,20] and {k["table"] for k in r[6]}==set(r[4]["sources"])=={"work_fact","time_fact","employee_dim"}
        rows=r[9]["keyed_gold"];assert r[9]["physical_rows"]==r[16]["rows"]==rows and r[16]["executed"]==1
        assert r[14]["digest"]==r[15]["reopened"]==r[16]["plan_digest"]
        rates=[];shares=[];individual=[]
        for month in ("2026-10","2026-11"):
            per=sorted((team,u,h) for m,team,u,h,v in rows if m==month)
            hours=sum(h for team,u,h in per);rates.append(sum(u for team,u,h in per)/hours)
            individual.append([u/h for team,u,h in per]);shares.append([h/hours for team,u,h in per])
        within=sum((n-b)*w for b,n,w in zip(*individual,shares[0]))
        mix=sum((n-b)*v for b,n,v in zip(*shares,individual[1]))
        assert r[10]==r[20] and r[20]["rates"]==rates==[6,4] and r[20]["within"]==within==-1 and r[20]["mix"]==mix==-1 and not r[20]["causal"]
        f=r[17]["physical"];assert f["day21"]["rows"]==rows and f["relabeled"]["rows"]!=rows and r[17]["legacy"]["error"]=="ValueError"
        for k in ("null","zero","scd"):assert f[k]["status"]=="gap" and f[k]["executed"]==0 and not f[k]["rows"]
        wrong=r[17]["relabeled_verdict"];assert wrong["validation"]["validation"]["status"]=="fail" and len(wrong["validation"]["differences"])==4
        assert r[19]["validation"]["validation"]["status"]=="pass" and r[19]["validation"]["differences"]==[]
        for check in [wrong,r[19]]:
            for item,src in (("artifact","original_artifact"),("readback","source_observation")):
                signed=check["signed"][item]; assert signed["document"]==check[src]
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(signed["key"])).verify(bytes.fromhex(signed["signature"]),rfc8785.dumps(signed["document"]))
        return "21/21 CASE-01 typed steps. Signed artifact and independent source readback, original/pinned scope, changed team labels at equal totals, day-21 exclusion, ambiguous dimension and null/zero branches verified. Two monthly rates 6 and 4, within-team -1 and composition -1; final result explicitly descriptive."
    assert id=="CASE-02" and set(r[6])==set(r[4]["sources"])
    for k,src in r[6].items():assert src["record"]["id"]==k and src["record"]["content_digest"]=="sha256:"+src["body_sha256"]
    assert r[9]["current"]==["current-policy"] and r[9]["exceptions"]==["training-exception"] and r[10]["unresolved"]
    assert r[14]["kind"]=="cited_rule_read" and r[15]["reopened"] and all(r[15][k]["error"]=="PermissionError" for k in ("denied","changed_plan"))
    assert all(r[17][k]["error"]=="PermissionError" for k in ("homonym","denial")) and all(v["error"]=="PermissionError" for v in r[17]["withdrawal"].values())
    expected={"current":{"current-policy"},"exceptions":{"training-exception"},"history":{"old-decision","2025-policy"}}
    for i in (16,20):
        assert r[i]["status"]=="cited" and r[i]["questions"]
        for kind,items in expected.items():
            assert {v["citation"]["key"] for v in r[i][kind]}==items==set(r[19]["independent_read"][kind])
            for v in r[i][kind]:
                cit=v["citation"];assert cit["sha256"]==r[6][cit["key"]]["body_sha256"] and v["applies"]==(kind!="history")
    assert r[19]["artifact"]["unresolved"] and r[19]["predetermined"]["excluded"]==["finance-homonym"]
    return "21/21 CASE-02 typed steps, pinned native citations to the current two-reviewer requirement and training exception, two historical references explicitly inapplicable, outstanding exception returned. Homonym, changed plan, denied delegation, withdrawn rule and invalidated old context observed; new feedback remained an inaccessible candidate."

def ac07(entries):
    expected={"T-AC07-P":2,"T-AC07-N":4,"T-AC07-R":6};assert {row["target"] for row in entries}==set(expected) and len(entries)==3
    for row in entries:
        d=read(checked(row["raw"]));obs=d["discovery"]
        assert [i["reason"] for i in obs]==["deadline","repeat"] and all(i["outcome"]=="blocked" and i["unresolved"] for i in obs)
        assert obs[0]["receipt"]==obs[1]["receipt"] and obs[0]["used"]==obs[1]["used"] and obs[0]["used"]["calls"]==1
        assert len(obs[0]["reads"])==1 and not obs[1]["reads"] and d["hard_gap"]["resolution"]=="block_and_record_gap"
        race=d["process_budget_race"]["race"]; assert len(race)==2 and {x["reason"] for x in race}=={"deadline","repeat"}
        assert {x["receipt"] for x in race}=={obs[0]["receipt"]} and sum(len(x["reads"]) for x in race)==1 and all(x["used"]["calls"]==1 and x["outcome"]=="blocked" for x in race)
        crash=d["process_budget_race"]["pre_settlement_death"]
        assert crash["exit"]==23 and crash["pending"]["state"]=="reserved" and crash["pending"]["reserved"]["calls"]==1
        resumed=crash["resumed"];assert resumed["reason"]=="repeat" and resumed["outcome"]=="blocked" and not resumed["reads"] and resumed["used"]["calls"]==1 and resumed["unresolved"]
        assert len(row["checks"])==expected[row["target"]] and all(v["actual"]==v["expected"] and v["passed"] for v in row["checks"])
    return "3/3 separate P/N/R scoped runs; original 2+4+6 assertions, retained hard gap and checkpoint, one charged native retrieval, duplicate query sent zero further reads, two worker competition, exit 23 before settlement and blocked recovered checkpoint with no second charge. Four modes of authorization and full platform certification are outside this AC."

def verify(node):
    if node=="W12-T05":
        folder=OUT.parent/"cases/W12-T05/attempt-001"; reg,end=ref(folder/"registration.json"),ref(folder/"end.json")
        p,r=read(checked(reg)),read(checked(end));assert r["registration"]==reg and r["exit_code"]==0
        finding=case(folder/"raw"); raw=[ref(f) for f in sorted((folder/"raw").glob("*"))]; first=r["started_at"];last=r["ended_at"]
        assert last<=p["until"];data=p["fixture"]["fixture.py"];isolation="Isolated CASE-01 local product run against synthetic work/time/dimension fixture."
    else:
        assert node in ("W12-T06","W12-A07");folder=OUT.parent/"evaluation"/(node+"-016-r2");reg,end=ref(folder/"protocol.json"),ref(folder/"result.json")
        p,r=read(checked(reg)),read(checked(end));assert r["protocol"]==reg
        entries=r["entries"];assert all(x["exit_code"]==0 and x["protocol"]==reg for x in entries)
        raw=[v for x in entries for v in x["files"]];assert all(checked(i) for i in raw)
        data=p["standard"];isolation=p["environment"];first=min(x["started"] for x in entries);last=max(x["finished"] for x in entries)
        finding=ac07(entries) if node=="W12-A07" else case(folder/"CASE-02-1")
    assert p["registered_at"]<=first<=last and p["candidate"]==read(OUT/"installed-reference.json")["candidate"]
    keynode=next(x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"] if x["id"]==node)
    proof=dict(status="PASS",criteria={"whole_card":finding},criterion_sha256=canonical(keynode),requirements={k:dict(status="PASS",finding=finding,evidence=end) for k in requirements(keynode)})
    return save("card-016-r2-"+node,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,
        recalculator=ref(Path(__file__).resolve()),nodes={node:proof},run_binding=dict(candidate=p["candidate"],dataset=data,runner=p["runner"] if node=="W12-T05" else p["driver"],raw=raw,
             registered_at=p["registered_at"],started_at=first,ended_at=last,window_sources=[reg,end,*raw],isolation=isolation,data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
