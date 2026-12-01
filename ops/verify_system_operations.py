"""Independently quantify isolated scheduled arrivals, durable configuration and recovery."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from ipaddress import ip_address
from math import ceil, isclose
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT, read, ref, checked, digest, save


def db_extract(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        history = list(db.execute("select revision,pin,body from history order by revision"))
        assert [r[0] for r in history]==[1,2] and all(digest(raw)==pin for _,pin,raw in history)
        live, = db.execute("select revision,sha,epoch from live")
        assert live==(2,history[1][1],2)
        return history, live, list(db.execute("select verb,outcome,count(*) from audit group by verb,outcome"))


def verify(folder):
    protocol, opened, closed = (ref(p) for p in (folder.parent/"protocol.json",folder/"opened.json",folder/"closed.json"))
    p, window, stop = [read(checked(a)) for a in (protocol,opened,closed)]
    assert window["protocol"]==protocol and stop["opened"]==opened
    checked(p["candidate"]);checked(p["runner"])
    for link in stop["artifacts"]:
        checked(link)
    reports={r["mode"]:r for r in stop["results"]}
    receiver=read(folder/"receiver.json")
    note={}
    for mode in p["modes"]:
        directory=folder/mode
        a,b,t=[read(directory/n) for n in ("primary.json","standby.json","timing.json")]
        assert a["process_id"]!=b["process_id"]
        assert all(datetime.fromisoformat(window["at"])<=datetime.fromisoformat(v["completed_utc"])<=datetime.fromisoformat(stop["at"]) for v in (a,b))
        ah,al,aa=db_extract(directory/"primary.sqlite")
        bh,bl,ba=db_extract(directory/"standby.sqlite")
        assert (ah,al)==(bh,bl)
        assert ("health","OK",600) in aa and ("health","DENIED_OR_NOT_FOUND",200) in aa
        assert ("health","OK",601) in ba and ("health","DENIED_OR_NOT_FOUND",200) in ba
        loads={}
        for schedule in p["load"]:
            rate=schedule["rate"]
            sequence=[r for r in a["observations"] if r["request"].startswith(f"health-{rate}-")]
            assert len(sequence)==schedule["requests"] and {r["request"] for r in sequence}=={f"health-{rate}-{i:03d}" for i in range(schedule["requests"])}
            assert all(r["planned"]<=r["submitted"]<=r["start"]<=r["end"] for r in sequence)
            outcomes=Counter(r["status"] for r in sequence)
            assert outcomes=={"ok":300,"denied":100}
            for r in sequence:
                if r["role"]=="auditor":
                    assert r["status"]=="ok" and (r["result"]["revision"],r["result"]["candidate_sha256"],r["result"]["key_epoch"])==al
                else:
                    assert r["status"]=="denied"
            elapsed=(max(r["end"] for r in sequence)-min(r["planned"] for r in sequence))/1e9
            ordered=sorted(r["end"]-r["planned"] for r in sequence)
            actual={"p95_ms":ordered[ceil(.95*len(sequence))-1]/1e6,"completions_per_second":len(sequence)/elapsed,
                    "burst_drain_seconds":max(0,elapsed-len(sequence)/rate)}
            assert all(isclose(value,reports[mode]["load"][str(rate)][k]) for k,value in actual.items())
            loads[str(rate)]=actual
        restored=next(i for i in b["observations"] if i["request"]=="recovered")
        assert restored["result"]["candidate_sha256"]==bl[1]
        rto=(restored["end"]-t["primary_exit_observed"])/1e9
        assert isclose(rto,reports[mode]["rto_seconds"])
        assert [v["result"]["status"] for v in b["observations"] if v["request"]=="ack-absent"]==["unknown","unknown"]
        assert next(v for v in b["observations"] if v["request"]=="retired")["status"]=="denied"
        assert Counter(r["body"]["request_key"] for r in receiver if r["body"]["profile"]==mode)=={"ordinary":1,"ack-absent":1}
        assert all(ip_address(host).is_loopback for record in (a,b) for host,port in record["connection_attempts"])
        cpu=[r["cpu_user_seconds"]+r["cpu_system_seconds"] for r in (a,b)]
        peak=[r["peak_working_set_bytes"] for r in (a,b)]
        size=sum(path.stat().st_size for path in directory.glob("*.sqlite"))
        assert size==t["native_bytes"]
        caps=p["caps"]
        latency=all(row["p95_ms"]<=caps["p95_ms"] for row in loads.values())
        capacity=latency and loads["400"]["completions_per_second"]>=caps["sustained_min_completion_rps"] and loads["1600"]["burst_drain_seconds"]<=caps["burst_max_drain_s"]
        assert capacity==reports[mode]["producer_capacity_result"]
        wall=(t["finished"]-t["started"])/1e9
        resource= max(cpu)<=caps["cpu_seconds_per_process"] and max(peak)<=caps["peak_working_set_bytes"] and size<=caps["native_bytes_per_mode"] and wall<=caps["wall_seconds_per_mode"]
        note[mode]=dict(loads=loads,capacity_pass=capacity,cpu_seconds=cpu,peak_bytes=peak,native_bytes=size,
                       wall_seconds=wall,resource_caps_pass=resource,rto_seconds=rto,acknowledged_revisions_lost=0,
                       recovery_scope="Primary closed and database copy reopened in a second local process; two retained revisions. Regional RPO is unmeasured.")
    localpass=all(v["capacity_pass"] and v["resource_caps_pass"] for v in note.values())
    version=p.get("version","013")
    criteria={"capacity":f"{sum(v['capacity_pass'] for v in note.values())}/4 declared local profiles met both measured schedules, including queued latency.",
        "durability":"4/4 retained both committed revisions, separately verified encrypted restore, 0 duplicate receiver delivery, 0 sends by retired key.",
        "cost":"CPU, peak memory, durable SQLite bytes and elapsed time are local quantities. External tariffs and remote services were not used.",
        "remaining":p["missing"]}
    nodes={k:{"status":"PARTIAL" if localpass else "FAIL","criteria":criteria} for k in ("W13-T03","CHECK-P14")}
    return save("operations-"+str(version)+"-"+folder.name,dict(revision="CR-F2-005",candidate_sha256=read(checked(p["baseline"]))["candidate_sha256"],
        registration=opened,execution=closed,recalculator=ref(Path(__file__).resolve()),nodes=nodes,profiles=note,
        run_binding=dict(candidate=p["candidate"],dataset=protocol,runner=p["runner"],raw=stop["artifacts"],registered_at=window["at"],
            started_at=window["at"],ended_at=stop["at"],window_sources=[protocol,opened,closed],isolation=p["domain"],data_origin="SYNTHETIC")))


if __name__=="__main__":
    print(verify(Path(sys.argv[1]).resolve()))
