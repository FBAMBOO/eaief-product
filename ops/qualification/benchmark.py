"""Collect and independently reduce local M16 load, cost counters and isolated recovery evidence."""
import argparse
from collections import defaultdict
from datetime import datetime,timezone
import gzip
from hashlib import sha256
from itertools import product
import json
from math import ceil
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
INSTRUMENTS={
    "graph":("experiments/W13/graph_capacity.py","84ebe90e677f038146c1ca7b8bbeb072ed48116c2d087b1aa017181eb072fd16"),
    "capacity":("E1/labs/operations/capacity.py","e7b054c41971f06733f1f7c00634fe76b842455df496b23c4f151c9b4c000e95"),
    "recovery":("E1/labs/operations/recovery.py","d076dae4af404905db45781acddfdb3e32c6730614990a45b4bfdc6f63e35ab0"),
    "postgres":("E1/labs/operations/pg_restore.py","922ae90a4f4ab66b654c1247cc0680d87b132a23821c269f57bc89e7f0130112"),
}


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


def store(path,value):
    path.write_bytes(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False).encode()+b"\n")


def p95(values):
    return sorted(values)[ceil(.95*len(values))-1]


def verify(condition,message):
    if not condition:
        raise ValueError(message)


def collect(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    commands=[]
    args={"graph":[out/"graph"],"capacity":["--out",out/"capacity","--seconds","18"],
          "recovery":["--out",out/"recovery"],"postgres":["--pg",pg,"--out",out/"postgres"],
          "profiles":[inputs,out/"profiles"]}
    modules={}
    for name,(relative,wanted) in INSTRUMENTS.items():
        module=(ROOT if name=="graph" else inputs)/relative
        verify(pin(module)==wanted,relative+" instrument digest")
        modules[name]=module
    modules["profiles"]=ROOT/"tests/deploy/lifecycle.py"
    env=dict(os.environ,PATH=str(pg)+os.pathsep+os.environ["PATH"])
    for name,module in modules.items():
        command=[sys.executable,"-I","-B",str(module),*map(str,args[name])]
        with (out/(name+".log")).open("wb") as log:
            completed=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=env,cwd=ROOT)
        commands.append(dict(phase=name,module=module.name,sha256=pin(module),returncode=completed.returncode))
        store(out/"commands.json",commands)
        if completed.returncode:
            raise RuntimeError("Failed phase "+name)
    return report(inputs,out)


def report(inputs,out):
    load=lambda name:json.loads((out/name).read_bytes())
    checks=[]
    def check(label,ok):
        checks.append(dict(case=label,passed=bool(ok)))
        verify(ok,label)
    limits=json.loads((inputs/"F11/contracts/deployment_profile.example.json").read_bytes())["slo_candidates"]
    grid=load("graph/cells.json")
    samples=defaultdict(list)
    with gzip.open(out/"graph/requests.jsonl.gz","rt",encoding="utf8") as reader:
        for line in reader:
            r=json.loads(line)
            n,factor,width=r["objects"],r["edge_factor"],r["workers"]
            allow=r["seq"]%8!=0
            verify(r["source_id"]==(r["seq"]*1597)%n and (r["tenant"]==r["source_id"]%2)==allow and
                   r["status"]==("allow" if allow else "deny") and r["neighbors"]==(factor if allow else 0) and
                   0<=r["queue_ms"]<=r["total_ms"],"Graph source, tenant or queue evidence")
            samples[n,factor,width].append(r)
    expected=set(product((1000,10000,100000),(1,10,100),(1,10,50)))
    check("all 27 distinct physical grid cells",set(samples)==expected and len(grid)==len(expected))
    graph=[]
    for cell in grid:
        k=(cell["objects"],cell["factor"],cell["workers"])
        items=samples.pop(k)
        arrivals=sorted((r["arrival_ns"]+delta,weight) for r in items for delta,weight in
                        ((0,1),(round(r["total_ms"]*1e6),-1)))
        pending=peak=0
        for _,delta in arrivals:
            pending+=delta
            peak=max(peak,pending)
        total=p95([r["total_ms"] for r in items])
        check(str(k)+" audited physical capacity",cell["edges"]==k[0]*k[1] and len(items)==cell["samples"]==max(8,3*k[2]) and
              {r["seq"] for r in items}==set(range(len(items))) and total==cell["p95_ms"] and
              sum(r["status"]=="allow" for r in items)==cell["allowed"] and max(r["queue_ms"] for r in items)==cell["queue_max_ms"] and
              cell["wall_s"]>0 and cell["throughput_per_second"]==len(items)/cell["wall_s"] and
              sum(r["status"]=="deny" for r in items)==cell["denied"] and cell["storage_bytes"]>0 and
              min(cell["cpu_s"],cell["build_cpu_s"],cell["build_seconds"])>=0 and pending==0)
        graph.append(dict(**cell,peak_outstanding=peak,queue_p95_ms=p95([r["queue_ms"] for r in items]),
                          within_core_candidate=total<=limits["core_p95_ms"]))
    conf=load("capacity/manifest.json")
    sources=load("capacity/checks.json")
    rates=defaultdict(list)
    seen={}
    with gzip.open(out/"capacity/requests.jsonl.gz","rt",encoding="utf8") as reader:
        for line in reader:
            r=dict(zip(conf["raw_columns"],json.loads(line),strict=True))
            ident=(r["variant"],r["seq"])
            allow=r["seq"]%11!=0
            verify(ident not in seen and r["oid"]==(r["seq"]*1597)%r["size"] and
                   (r["tenant"]==r["oid"]%2)==allow and r["result"]==("allow" if allow else "deny") and
                   r["client_latency_ms"]>=0,"Duplicate or inconsistent per-request authority")
            seen[ident]=r
            rates[r["size"],r["variant"],r["concurrency"]].append(r)
    check("reference tiers × direct/worker × widths",set(rates)==set(product((1000,100000,1000000),
          ("in_process","worker_ipc"),(1,10,50))))
    expected_states={(n,"scale",t) for n in (1000,100000,1000000) for t in ("in_process","worker_ipc")}
    expected_states.update((100000,"end",t) for t in ("in_process","worker_ipc"))
    check("complete unique source-state inventory",len(sources["states"])==len(expected_states) and
          {(s["size"],s["phase"],s["variant"]) for s in sources["states"]}==expected_states)
    for s in sources["states"]:
        # The signed driver appends steady ranges to the original 100k range list after its scale snapshot.
        rows=[seen[s["variant"],seq] for start,stop in s["ranges"] for seq in range(start,stop)
              if s["phase"]=="end" or seen[s["variant"],seq]["phase"]!="steady"]
        check(s["phase"]+str((s["size"],s["variant"]))+" independently read source audit and effects",
              len(rows)==s["audits"]==s["expected"] and all(r["size"]==s["size"] for r in rows) and
              {r["seq"] for r in rows}=={seq for (variant,seq),v in seen.items() if variant==s["variant"] and
                    v["size"]==s["size"] and (s["phase"]=="end" or v["phase"]!="steady")} and len({r["seq"] for r in rows})==len(rows) and
              sum(r["result"]=="deny" for r in rows)==s["denials"] and s["incorrect"]==s["effect_mismatches"]==0 and
              sum(r["result"]=="allow" and r["seq"]%10==0 for r in rows)==s["effects"])
    tiers=[]
    for (size,mode,width),entries in sorted(rates.items()):
        stable=[r for r in entries if r["phase"]=="steady"]
        cpus=defaultdict(list)
        for r in entries:
            cpus[r["worker_pid"]].append(r["worker_process_cpu_seconds"])
        tier_states=[s for s in sources["states"] if s["size"]==size and s["variant"]==mode]
        tiers.append(dict(objects=size,topology=mode,concurrency=width,samples=len(entries),steady_samples=len(stable),
                          denied=sum(r["result"]=="deny" for r in entries),p95_ms=p95([r["client_latency_ms"] for r in entries]),
                          graph_or_source_storage_bytes=max(s["db_bytes"] for s in tier_states),
                          sampled_worker_cpu_span_s=sum(max(ts)-min(ts) for ts in cpus.values())))
    profiles=[json.loads(line) for line in (out/"profiles/checks.jsonl").read_bytes().splitlines()]
    receipts=[json.loads(line) for line in (out/"profiles/receipts.jsonl").read_bytes().splitlines()]
    for name in ("local","private","public","hybrid"):
        checks_by_profile={r["case"]:r["passed"] for r in profiles if r["profile"]==name}
        check(name+" complete deployment, recovery and external receipts",
              all(checks_by_profile.values()) and all(checks_by_profile.get(k) for k in
              ("cutover","effects-survive-rollback","wrong-role","logical-zones","old-key-rejected","uncertain-holds-restore")) and
              sorted((r["revision"],r["label"]) for r in receipts if r["profile"]==name)==[(1,"first"),(2,"rotated"),(4,"lost")])
    recovery=load("recovery/checks.json")
    restored=load("postgres/results.json")
    check("separate PostgreSQL 16.16 archive high-water and current authority",restored["tested_version"]=="16.16" and
          restored["archive_sha256"]==pin(out/"postgres/synthetic_snapshot.dump") and
          restored["journal"]==[[1,"revoke"],[2,"unknown"]] and restored["actual_post_restore"]==restored["expected_post_restore"]==[[False,2],"unknown"] and
          all(r["passed"] and r["expected"]==r["actual"] for r in restored["checks"]))
    check("rotation, deletion, uncertain effect and revocation",recovery["candidate_failures"]==0 and
          recovery["negative_control_failures"]==2 and recovery["replayed_journal"]==[[1,"revoke"],[2,"rotate"],[3,"uncertain"],[4,"delete"]])
    check("steady admission clock",sources["elapsed_steady_s"]>=18)
    result=dict(schema="eaief-local-qualification-v1",graph=graph,reference_tiers=tiers,
                steady_seconds=sources["elapsed_steady_s"],total_requests=len(seen),completed_profiles=4,
                unit_cost={"disk":"bytes at observed grid / source tiers","cpu":"per-cell CPU and observed worker spans; spans can include adjacent workload",
                           "time":"per-cell wall/build seconds and end-to-end ms","external_service_requests":0,"currency_rate":None,"currency_cost":None},
                service_targets=dict(candidates=limits,core_measured_p95_max_ms=max(r["p95_ms"] for r in graph),
                                     policy_only_ms=None,invalidation_cleanup_s=None,site_rpo_minutes=None,site_rto_minutes=None,
                                     observed_recovery_loss_positions=0,local_archive_restore_and_replay_ms=restored["native_restore_and_replay_ms"],
                                     ratified_sla=False),
                scope="Local graph reads, synthetic admissions, four logical contracts, isolated native restore and authorization replay",
                limits="Short same-host samples. Physical sites, cloud/provider rates, regional recovery, separate PDP timing and enterprise SLA unmeasured.")
    store(out/"report.json",result)
    store(out/"assertions.json",checks)
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("collect","report"))
    cli.add_argument("--verified",type=Path,required=True)
    cli.add_argument("--pg",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.mode=="collect":
        if not args.pg:
            cli.error("collect needs the local PostgreSQL 16.16 bin directory")
        value=collect(args.verified.resolve(),args.pg.resolve(),args.out.resolve())
    else:
        value=report(args.verified.resolve(),args.out.resolve())
    print(len(value["graph"]),len(value["reference_tiers"]),value["total_requests"])
