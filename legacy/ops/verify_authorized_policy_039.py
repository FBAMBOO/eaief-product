"""Recompute 024 authorized-read latency from native interpreter event timestamps."""
import ast
from collections import Counter,defaultdict
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,read,checked,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-039/policy-read-024"
PRIOR=OUT.parent/"remediation-037/keyed-withdrawal-024"


def stats(samples):
    n=len(samples);rank=ceil(.95*n);v=sorted(samples)
    return dict(n=n,nearest_rank=rank,p95_ns=v[rank-1],p95_ms=v[rank-1]/1e6,over_50_ms=sum(x>50_000_000 for x in v),
                min_ns=v[0],max_ns=v[-1],within_50_ms=v[rank-1]<=50_000_000)


def existing(candidate):
    history=[]
    for folder in sorted((OUT.parent/"acceptance/ordinary-metadata-latency").glob("run-*")):
        p=folder/"registration.json"
        if not p.exists():continue
        specification=read(p)
        if specification["candidate"]!=candidate:continue
        end=read(folder/"end.json");assert end["registration"]==ref(p)
        [raw]=end["raw"];obs=read(checked(raw));phases={ph:stats([r["elapsed_ns"] for r in obs["rows"] if r["phase"]==ph]) for ph in ("allowed","withdrawn")}
        assert all(x["n"]==100 for x in phases.values())
        history.append(dict(kind="HTTP metadata request/response",candidate=candidate,registration=ref(p),raw=raw,
                             fixture=specification["fixture"],phases=phases,scope="TLS client GET through reading response. Different route and timing boundaries."))
    assert len(history)==2
    for name in ("subscription-policy","subscriber-audit-component","subscriber-ordinary"):
        folder=OUT.parent/("remediation-033" if name=="subscriber-ordinary" else "remediation-031")
        p=folder/"review"/(name+".json");r=read(p);assert r["candidate"]!=candidate
        history.append(dict(kind="subscription policy sections",candidate=r["candidate"],review=ref(p),scope="Different immutable package and subscribed report operation.",
            p95_ms={ph:row.get("policy_p95_ms",row.get("policy_including_audit_p95_ms")) for ph,row in r["phases"].items()}))
    store=OUT.parent/"remediation-025/source-write-boundary"
    reg=read(store/"registration.json");e=read(store/"execution.json");assert reg["candidate"]==candidate
    src=read(checked(e["receiver"]));phases={phase:stats([v["elapsed_ns"] for v in src if v["phase"]==phase]) for phase in ("enabled","withdrawn","reenrolled")}
    assert all(x["n"]==100 for x in phases.values())
    history.append(dict(kind="source work order execution",candidate=candidate,registration=ref(store/"registration.json"),receiver=e["receiver"],phases=phases,
                        scope="Time around normal work-order execute call. Includes business execution; a policy-only span was not recorded."))
    e1=ROOT/".runtime/verified/E1";index=e1/"poc/P02/raw/index.json";bench=[]
    for row in read(index):
        if row["path"].endswith("/metrics.json"):
            p=e1/row["path"];assert ref(p)["sha256"]==row["sha256"];v=read(p)
            if "policy_sample_size" in v:
                bench.append(dict(dataset=row["path"],raw_sha256=row["sha256"],samples=v["policy_sample_size"],reported_policy_ms=v["policy_p95_ms"],
                                  reported_boundary_ms=v["boundary_p95_ms_including_test_handshake"]))
    assert bench
    return dict(legacy_reports=history,baseline_metrics=dict(raw_index_sha256=ref(index)["sha256"],reported=bench,
            scope="Original E1 PDP measurements are signed-baseline comparator reports, bound to the E1 fixture. They are not 024 ContextService timings."))


def verify():
    seal=ref(AREA/"end.json");e=read(checked(seal));reg=read(checked(e["registration"]))
    source=read(checked(reg["existing_keys"]));old_review=read(checked(reg["old_review"]))
    assert reg["candidate"]==e["candidate"]==source["candidate"] and reg["expected_reads"]==252 and reg["limit_ns"]==50_000_000
    criterion=next(c["criterion"] for n in read(checked(reg["standard"]))["nodes"] if n["id"]=="CHECK-P02" for c in n["detail"]["criteria"] if c["id"]=="P02.5")
    assert criterion==reg["criterion"] and "50ms" in criterion
    checked(reg["program"])
    with ZipFile(checked(e["candidate"])) as bundle:
        data=bundle.read(reg["member"]);assert sha256(data).hexdigest()==reg["member_sha256"] and sha256(bundle.read("tests/context/context_fixture.py")).hexdigest()==reg["fixture_sha256"]
    cls=next(n for n in ast.parse(data).body if isinstance(n,ast.ClassDef) and n.name=="ContextService")
    names={n.name:n for n in cls.body if isinstance(n,ast.FunctionDef)}
    pointers={k:names[k].lineno for k in ("reopen","_open","_state","_authority","_confirm_sources")}
    per=defaultdict(lambda:defaultdict(list));all_rows=[];found=set();old_shapes=set();old_pins={r["sha256"] for r in source["rows"]};orig=set()
    for pin in e["rows"]:
        r=read(checked(pin));old=read(checked(r["original"]));assert r["registration"]==e["registration"] and r["original"]["sha256"] in old_pins
        key=(r["mode"],r["variant"],r["seed"]);assert key==(old["mode"],old["variant"],old["seed"]) and key not in found
        found.add(key);orig.add(r["original"]["sha256"]);old_shapes.add(tuple(sorted(old.keys())))
        assert old["started"]<old["ended"] and r["receiver_count"]==0 and "QueryPerformanceCounter" in r["clock"]
        assert r["context"]==old["context"] and r["permitted"]["actor"]==r["withdrawn"]["actor"]=="analyst"
        assert r["permitted"]["task"]==r["withdrawn"]["task"]==old["source_grant"]["task"]
        assert r["permitted"]["allow"] and not r["withdrawn"]["allow"]
        before,after=r["permitted"]["evidence"],r["withdrawn"]["evidence"]
        assert before["entity"]==after["entity"]==old["source_grant"]["evidence"]["entity"] and before["version"]==old["source_grant"]["evidence"]["version"]
        assert after["version"]==before["version"]+1 and after["sha256"]!=before["sha256"]
        samples=r["readings"];assert [v["repeat"] for v in samples]==[1,2,3]
        order=[]
        for row in samples:
            assert reg["registered_at"]<=row["started"]<=row["ended"]<=e["finished"] and row["prompt_sha256"]==old["opened_body"]
            events=row["events"];expected=["reopen","_authority","_authority","_authority","_authority","_confirm_sources","_confirm_sources","reopen"]
            assert [z[0] for z in events]==expected and [z[1] for z in events]==["start","start","return","start","return","start","return","return"]
            ticks=[row["enter_ns"],*[v[2] for v in events],row["leave_ns"]]
            assert all(a<b for a,b in zip(ticks,ticks[1:]))
            t=[e[2] for e in events];first=t[2]-t[1];second=t[4]-t[3];witness=t[6]-t[5];summed=first+second+witness
            measured=dict(authority_first=first,authority_revalidation=second,authority_both=first+second,source_witness=witness,
                          nonoverlapping_components=summed,reopen_inside=t[-1]-t[0],whole_caller=row["leave_ns"]-row["enter_ns"])
            assert 0<summed<=measured["reopen_inside"]<=measured["whole_caller"]
            for group in (key[0],"all"):
                for k,v in measured.items():per[group][k].append(v)
            all_rows.append(dict(mode=key[0],variant=key[1],seed=key[2],repeat=row["repeat"],nanoseconds=measured,raw=pin))
            order.append((row["enter_ns"],row["leave_ns"]))
        assert all(a[1]<b[0] for a,b in zip(order,order[1:])) and order[-1][1]<r["owner_write"][0]<r["owner_write"][1]
        for g in (key[0],"all"):per[g]["owner_write"].append(r["owner_write"][1]-r["owner_write"][0])
    assert len(found)==len(orig)==len(old_pins)==84 and orig==old_pins and len(all_rows)==252 and len(old_shapes)==1
    prior_fields=set(next(iter(old_shapes)));assert prior_fields.intersection({"clock","events","elapsed_ns","authority_ns","policy_ns","readings"})==set()
    result={g:{k:stats(a) for k,a in measures.items()} for g,measures in per.items()}
    assert all(result[k]["whole_caller"]["n"]==126 and result[k]["owner_write"]["n"]==42 for k in ("fixed","free"))
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),sealed=seal,registration=e["registration"],candidate=e["candidate"],
        criterion=criterion,method_source_lines=pointers,keys=len(found),successful_authorized_reads=len(all_rows),
        independently_recomputed=result,own_withdrawals=len(found),historical=existing(e["candidate"]),existing_key_evidence=reg["old_review"],
        existing_keys_fields=sorted(prior_fields),key_rows=all_rows,
        authorized_read_budget_subcheck_pass=all(result[g]["whole_caller"]["within_50_ms"] for g in ("fixed","free","all")),
        overall_check_closed=False,scope="The whole successful local reopen contains all synchronous policy enforcement for this read and includes business processing. Its P95 is an upper bound for the policy work on this population. The separate authority and witness spans identify two concrete enforcement functions. The owner-write series is separate. No model delivery, new denied request or HTTP request was made. Broader CHECK-P02 controls and channels retain their own acceptance conditions."))


if __name__=="__main__":print(verify())
