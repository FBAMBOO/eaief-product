"""Repeat the registered four-profile workload twice with external host counters and queue/service timing."""
from collections import defaultdict
import math
from pathlib import Path
import sys
from threading import Event,Thread
import time
import psutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_versioned_capacity as subject
from system_source_acceptance import BASE,ROOT,ref,read,save,now

SELF=Path(__file__).resolve()
def decompose(folder):
    totals={}
    failures=[]
    closed=read(folder/"closed.json")
    for row in closed["results"]:
        mode=row["mode"]
        if not row["producer_capacity_result"]:failures.append(mode)
        grouped=defaultdict(list)
        for x in read(folder/mode/"primary.json")["observations"]:
            if "planned" in x:grouped[x["request"].split("-")[1]].append(x)
        totals[mode]={}
        for rate,items in grouped.items():
            assert len(items)==400
            stages={"enqueue":("submitted","planned"),"queue":("start","submitted"),"operation":("end","start"),"overall":("end","planned")}
            totals[mode][rate]={name:sorted((i[end]-i[begin])/1e6 for i in items)[math.ceil(len(items)*.95)-1] for name,(end,begin) in stages.items()}
    return dict(closed=ref(folder/"closed.json"),failed_profiles=failures,p95_ms=totals)


def run(ver):
    base,pkg=subject.select(ver)
    cap=base/"capacity";frozen=cap/"protocol.json";plan=read(frozen)
    folder=cap/"series-001";folder.mkdir()
    before=ref(cap/"run-001/closed.json")
    registration=dict(candidate=ref(pkg),original=ref(frozen),observed_first=before,runner=ref(SELF),registered_at=now(),
        repeats=2,window="Two consecutive full cold reference trials, irrespective of any individual result.",
        assessment="Describe each complete run including the first. A missed limit remains a failure. Aggregate host metrics do not by themselves establish why a limit was missed.",
        sources="Original per-request planned, submitted, native start and final response; external host counters, no private process enumeration.")
    save(folder/"registration.json",registration)
    trial=subject.trial;trial.protocol=lambda:plan
    def verify():
        ledger=read(ROOT/read(BASE/"dispatch/current.json")["ledger"]["path"])
        assert ledger["reference_candidate"]==plan["candidate"]==ref(pkg)
        assert ledger["nodes"]["S-SCOPE-W13-T03"]["receipt"]==plan["scope"]
    verify();done=Event();samples=[]
    def measure():
        psutil.cpu_percent()
        while not done.wait(.25):
            counters=psutil.disk_io_counters()
            samples.append(dict(at=now(),perf_ns=time.perf_counter_ns(),cpu_percent=psutil.cpu_percent(),available_bytes=psutil.virtual_memory().available,
                disk=dict(read_bytes=counters.read_bytes,write_bytes=counters.write_bytes,reads=counters.read_count,writes=counters.write_count)))
    observer=Thread(target=measure);observer.start();start=now()
    try:
        for seq in (2,3):
            verify()
            assert not (cap/f"run-{seq:03d}").exists()
            trial.execute();verify()
    finally:
        done.set();observer.join();save(folder/"host-counters.json",samples)
    rows=[decompose(cap/f"run-{i:03d}") for i in (1,2,3)]
    save(folder/"result.json",dict(candidate=ref(pkg),registration=ref(folder/"registration.json"),started_at=start,ended_at=now(),
        rows=rows,host_counters=ref(folder/"host-counters.json")))


if __name__=="__main__":run(sys.argv[1])

